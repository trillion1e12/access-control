package com.tmc.attendance.attendance;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.security.access.AccessDeniedException;
import org.springframework.security.core.Authentication;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.stereotype.Service;

import com.tmc.attendance.attendance.dto.AttendanceResponse;
import com.tmc.attendance.attendance.dto.CreateAttendanceRequest;
import com.tmc.attendance.user.AppUser;
import com.tmc.attendance.user.UserRepository;
import com.tmc.attendance.user.UserRole;

@Service
public class AttendanceService {
    private final AttendanceRepository attendanceRepository;
    private final UserRepository userRepository;
    private final AttendanceMapper attendanceMapper;

    public AttendanceService(
            AttendanceRepository attendanceRepository,
            UserRepository userRepository,
            AttendanceMapper attendanceMapper
    ) {
        this.attendanceRepository = attendanceRepository;
        this.userRepository = userRepository;
        this.attendanceMapper = attendanceMapper;
    }

    public AttendanceResponse createAttendance(CreateAttendanceRequest request) {
        AppUser appUser = userRepository.findById(request.userId()).orElseThrow();
        Attendance attendance = attendanceMapper.toEntity(request, appUser);
        Attendance createAttendance = attendanceRepository.save(attendance);
        return attendanceMapper.toResponse(createAttendance);
    }

    /**
     * Records the entry or exit carried by a message. Recording the same event id
     * twice keeps a single row.
     *
     * @return false when the event had already been recorded
     * @throws InvalidAttendanceMessageException
     *             when a required field is missing or the user does not exist
     */
    public boolean recordAttendance(AttendanceMessage message) {
        if (message.eventId() == null || message.userId() == null || message.event() == null) {
            throw new InvalidAttendanceMessageException("Attendance message is missing a required field");
        }
        if (attendanceRepository.existsBySourceEventId(message.eventId())) {
            return false;
        }
        AppUser appUser = userRepository.findById(message.userId())
                .orElseThrow(() -> new InvalidAttendanceMessageException(
                        "Attendance message refers to unknown user " + message.userId()));
        try {
            attendanceRepository.saveAndFlush(attendanceMapper.toEntity(message, appUser));
            return true;
        } catch (DataIntegrityViolationException e) {
            // Another consumer stored the same event between the check and the insert.
            if (attendanceRepository.existsBySourceEventId(message.eventId())) {
                return false;
            }
            throw e;
        }
    }

    public List<AttendanceResponse> getAttendances(Instant start, Instant end) {
        List<Attendance> attendances = attendanceRepository.findByCreatedAtBetweenOrderByCreatedAtAsc(start, end);
        return attendances.stream().map(attendanceMapper::toResponse).toList();
    }

    public List<AttendanceResponse> getAttendancesByUserId(
            UUID userId,
            Instant start,
            Instant end,
            Authentication authentication
    ) {
        AppUser targetUser = userRepository.findById(userId).orElseThrow();
        if (!canViewAttendanceOf(authentication, targetUser)) {
            throw new AccessDeniedException(
                    "User " + authentication.getName() + " may not view attendance of user " + userId);
        }
        List<Attendance> attendances = attendanceRepository
                .findByAppUserIdAndCreatedAtBetweenOrderByCreatedAtAsc(userId, start, end);
        return attendances.stream().map(attendanceMapper::toResponse).toList();
    }

    private boolean canViewAttendanceOf(Authentication authentication, AppUser targetUser) {
        boolean isAdmin = authentication.getAuthorities()
                .stream()
                .anyMatch(authority -> UserRole.ADMIN.toAuthorityString().equals(authority.getAuthority()));
        boolean isSelf = authentication.getName().equals(targetUser.getEmail());
        return isAdmin || isSelf;
    }
}
