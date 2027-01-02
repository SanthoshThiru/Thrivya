package com.example.thrivya.model;

import jakarta.persistence.*;
import lombok.*;
import java.time.Instant;

@Entity
@Table(name = "model_deployment_audit_events", indexes = {
        @Index(name = "idx_model_deployment_audit_created", columnList = "created_at"),
        @Index(name = "idx_model_deployment_audit_registry", columnList = "registry_entry_id")
})
@Getter @Setter @NoArgsConstructor @AllArgsConstructor @Builder
public class ModelDeploymentAuditEvent {
    @Id @GeneratedValue(strategy = GenerationType.IDENTITY) private Long id;
    @Column(name = "registry_entry_id", nullable = false) private Long registryEntryId;
    @Column(name = "task", nullable = false, length = 100) private String task;
    @Column(name = "model_name", nullable = false, length = 100) private String modelName;
    @Column(name = "model_version", nullable = false, length = 160) private String modelVersion;
    @Column(name = "event_type", nullable = false, length = 40) private String eventType;
    @Column(name = "actor_user_id", nullable = false) private Long actorUserId;
    @Column(name = "details", nullable = false, columnDefinition = "TEXT") private String details;
    @Column(name = "created_at", nullable = false, updatable = false) private Instant createdAt;
    @PrePersist void beforeInsert() { if(createdAt==null) createdAt=Instant.now(); }
}
