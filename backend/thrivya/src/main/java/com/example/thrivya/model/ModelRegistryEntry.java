package com.example.thrivya.model;

import jakarta.persistence.*;
import lombok.*;
import java.time.Instant;

@Entity
@Table(name = "model_registry_entries", uniqueConstraints = {
        @UniqueConstraint(name = "uk_model_registry_task_name_version", columnNames = {"task", "model_name", "model_version"})
}, indexes = {
        @Index(name = "idx_model_registry_task_name_status", columnList = "task, model_name, status")
})
@Getter @Setter @NoArgsConstructor @AllArgsConstructor @Builder
public class ModelRegistryEntry {
    @Id @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 100) private String task;
    @Column(name = "model_name", nullable = false, length = 100) private String modelName;
    @Column(name = "model_version", nullable = false, length = 160) private String modelVersion;
    @Column(name = "evaluation_report_id", nullable = false) private Long evaluationReportId;
    @Column(name = "comparison_id") private Long comparisonId;
    @Column(name = "artifact_relative_path", nullable = false, length = 500) private String artifactRelativePath;
    @Column(name = "artifact_sha256", nullable = false, length = 64) private String artifactSha256;
    @Column(name = "artifact_verified_at") private Instant artifactVerifiedAt;
    @Enumerated(EnumType.STRING) @Column(nullable = false, length = 20) private ModelRegistryStatus status;
    @Column(name = "created_at", nullable = false, updatable = false) private Instant createdAt;
    @Column(name = "updated_at", nullable = false) private Instant updatedAt;
    @Column(name = "approved_by_user_id") private Long approvedByUserId;
    @Column(name = "approved_at") private Instant approvedAt;
    @Column(name = "approval_note", columnDefinition = "TEXT") private String approvalNote;
    @Column(name = "rejection_note", columnDefinition = "TEXT") private String rejectionNote;
    @Version private Long version;

    @PrePersist void beforeInsert() { Instant now=Instant.now(); if(createdAt==null) createdAt=now; updatedAt=now; if(status==null) status=ModelRegistryStatus.CANDIDATE; }
    @PreUpdate void beforeUpdate() { updatedAt=Instant.now(); }
}
