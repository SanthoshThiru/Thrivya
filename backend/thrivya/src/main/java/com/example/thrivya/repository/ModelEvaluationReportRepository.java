package com.example.thrivya.repository;

import com.example.thrivya.model.ModelEvaluationReport;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface ModelEvaluationReportRepository extends JpaRepository<ModelEvaluationReport, Long> {
    List<ModelEvaluationReport> findAllByOrderByCreatedAtDesc();
}
