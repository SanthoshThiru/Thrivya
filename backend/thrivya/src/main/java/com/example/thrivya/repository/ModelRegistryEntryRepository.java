package com.example.thrivya.repository;

import com.example.thrivya.model.ModelRegistryEntry;
import com.example.thrivya.model.ModelRegistryStatus;
import org.springframework.data.jpa.repository.JpaRepository;
import java.util.List;
import java.util.Optional;

public interface ModelRegistryEntryRepository extends JpaRepository<ModelRegistryEntry, Long> {
    Optional<ModelRegistryEntry> findByTaskIgnoreCaseAndModelNameIgnoreCaseAndModelVersionIgnoreCase(String task, String modelName, String modelVersion);
    List<ModelRegistryEntry> findAllByOrderByCreatedAtDesc();
    List<ModelRegistryEntry> findAllByTaskIgnoreCaseAndModelNameIgnoreCaseOrderByCreatedAtDesc(String task, String modelName);
    Optional<ModelRegistryEntry> findFirstByTaskIgnoreCaseAndModelNameIgnoreCaseAndStatus(String task, String modelName, ModelRegistryStatus status);
}
