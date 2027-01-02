package com.example.thrivya.model;

import jakarta.persistence.*;
import lombok.*;

import java.time.Instant;

@Entity
@Table(
        name = "model_evaluation_reports",
        indexes = {
                @Index(name = "idx_model_eval_task_created", columnList = "task, created_at"),
                @Index(name = "idx_model_eval_model_version", columnList = "model_name, model_version")
        }
)
@Getter
@Setter
@NoArgsConstructor
@AllArgsConstructor
@Builder
public class ModelEvaluationReport {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 100)
    private String task;

    @Column(name = "model_name", nullable = false, length = 100)
    private String modelName;

    @Column(name = "model_version", nullable = false, length = 100)
    private String modelVersion;

    @Column(name = "dataset_name", length = 180)
    private String datasetName;

    @Column(name = "sample_count", nullable = false)
    private Integer sampleCount;

    @Column(name = "evaluation_status", nullable = false, length = 80)
    private String evaluationStatus;

    @Column(name = "metrics_json", nullable = false, columnDefinition = "TEXT")
    private String metricsJson;

    @Column(name = "evaluation_notes", nullable = false, columnDefinition = "TEXT")
    private String evaluationNotes;

    @ManyToOne(fetch = FetchType.LAZY, optional = false)
    @JoinColumn(name = "generated_by_user_id", nullable = false, updatable = false)
    private User generatedBy;

    @Column(name = "created_at", nullable = false, updatable = false)
    private Instant createdAt;

    @PrePersist
    void beforeCreate() {
        if (createdAt == null) createdAt = Instant.now();
    }
}
