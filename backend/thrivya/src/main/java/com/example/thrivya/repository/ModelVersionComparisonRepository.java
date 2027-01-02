package com.example.thrivya.repository;

import com.example.thrivya.model.ModelVersionComparison;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface ModelVersionComparisonRepository
        extends JpaRepository<ModelVersionComparison, Long> {

    List<ModelVersionComparison> findAllByOrderByCreatedAtDesc();
}
