package com.example.thrivya.model;

import jakarta.persistence.*;
import lombok.*;

import java.time.Instant;

@Entity
@Table(
        name = "model_version_comparisons",
        indexes = {
                @Index(name = "idx_model_version_comparison_created", columnList = "created_at"),
                @Index(name = "idx_model_version_comparison_task", columnList = "task")
        }
)
@Getter
@Setter
@NoArgsConstructor
@AllArgsConstructor
@Builder
public class ModelVersionComparison {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @ManyToOne(fetch = FetchType.LAZY, optional = false)
    @JoinColumn(name = "baseline_report_id", nullable = false, updatable = false)
    private ModelEvaluationReport baselineReport;

    @ManyToOne(fetch = FetchType.LAZY, optional = false)
    @JoinColumn(name = "candidate_report_id", nullable = false, updatable = false)
    private ModelEvaluationReport candidateReport;

    @Column(nullable = false, length = 100)
    private String task;

    @Column(name = "model_name", nullable = false, length = 100)
    private String modelName;

    @Column(name = "comparison_status", nullable = false, length = 80)
    private String comparisonStatus;

    @Column(name = "decision_guidance", nullable = false, length = 100)
    private String decisionGuidance;

    @Column(name = "comparison_json", nullable = false, columnDefinition = "TEXT")
    private String comparisonJson;

    @ManyToOne(fetch = FetchType.LAZY, optional = false)
    @JoinColumn(name = "compared_by_user_id", nullable = false, updatable = false)
    private User comparedBy;

    @Column(name = "created_at", nullable = false, updatable = false)
    private Instant createdAt;

    @PrePersist
    void beforeCreate() {
        if (createdAt == null) createdAt = Instant.now();
    }
}
