package com.example.thrivya.repository;

import com.example.thrivya.model.ModelDeploymentAuditEvent;
import org.springframework.data.jpa.repository.JpaRepository;
import java.util.List;

public interface ModelDeploymentAuditEventRepository extends JpaRepository<ModelDeploymentAuditEvent, Long> {
    List<ModelDeploymentAuditEvent> findAllByOrderByCreatedAtDesc();
    List<ModelDeploymentAuditEvent> findAllByRegistryEntryIdOrderByCreatedAtDesc(Long registryEntryId);
}
