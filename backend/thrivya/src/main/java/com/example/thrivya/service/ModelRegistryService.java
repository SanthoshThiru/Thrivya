
package com.example.thrivya.service;

import com.example.thrivya.dto.request.RegisterModelVersionRequest;
import com.example.thrivya.model.*;
import com.example.thrivya.repository.*;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

import java.io.InputStream;
import java.nio.file.*;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.*;

@Service
@RequiredArgsConstructor
public class ModelRegistryService {

    private static final int MINIMUM_SAMPLES_PER_VERSION = 30;

    private final UserRepository users;
    private final ModelEvaluationReportRepository reports;
    private final ModelVersionComparisonRepository comparisons;
    private final ModelRegistryEntryRepository registry;
    private final ModelDeploymentAuditEventRepository audit;
    private final ObjectMapper mapper;
    private final AiServiceClient aiServiceClient;

    @Value("${thrivya.models.artifact-root:./model-artifacts}")
    private String artifactRoot;

    @Transactional
    public Map<String, Object> register(
            String email,
            RegisterModelVersionRequest request
    ) {
        User actor = actor(email);

        ModelEvaluationReport report = reports.findById(
                request.getEvaluationReportId()
        ).orElseThrow(() -> notFound("Evaluation report not found."));

        requireSame(
                report.getTask(),
                request.getTask(),
                "Task does not match evaluation report."
        );

        requireSame(
                report.getModelName(),
                request.getModelName(),
                "Model name does not match evaluation report."
        );

        requireSame(
                report.getModelVersion(),
                request.getModelVersion(),
                "Model version does not match evaluation report."
        );

        if (registry.findByTaskIgnoreCaseAndModelNameIgnoreCaseAndModelVersionIgnoreCase(
                request.getTask(),
                request.getModelName(),
                request.getModelVersion()
        ).isPresent()) {
            throw conflict("This task/model/version is already registered.");
        }

        if (request.getComparisonId() != null) {

            ModelVersionComparison comparison = comparisons.findById(
                    request.getComparisonId()
            ).orElseThrow(() -> notFound("Comparison not found."));

            if (!Objects.equals(
                    comparison.getCandidateReport().getId(),
                    report.getId()
            )) {
                throw conflict(
                        "The comparison candidate report does not match this registry entry."
                );
            }
        }

        String relative = request.getArtifactRelativePath()
                .replace('\\', '/');

        if (relative.startsWith("/")
                || relative.contains("../")
                || relative.equals("..")) {
            throw badRequest(
                    "Artifact path must be relative to the configured artifact root."
            );
        }

        ModelRegistryEntry entry = registry.save(
                ModelRegistryEntry.builder()
                        .task(request.getTask().trim())
                        .modelName(request.getModelName().trim())
                        .modelVersion(request.getModelVersion().trim())
                        .evaluationReportId(report.getId())
                        .comparisonId(request.getComparisonId())
                        .artifactRelativePath(relative)
                        .artifactSha256(
                                request.getArtifactSha256().toLowerCase(Locale.ROOT)
                        )
                        .status(ModelRegistryStatus.CANDIDATE)
                        .build()
        );

        record(
                entry,
                actor,
                "REGISTERED",
                "Registered as candidate; not approved or active."
        );

        return view(entry);
    }

    @Transactional
    public Map<String, Object> verifyArtifact(String email, Long id) {

        User actor = actor(email);
        ModelRegistryEntry entry = get(id);

        if (entry.getStatus() == ModelRegistryStatus.REJECTED
                || entry.getStatus() == ModelRegistryStatus.RETIRED) {
            throw conflict(
                    "Rejected or retired versions cannot be verified for deployment."
            );
        }

        try {
            Path configuredRoot = Paths.get(artifactRoot)
                    .toAbsolutePath()
                    .normalize();

            if (!Files.isDirectory(configuredRoot)) {
                throw new ResponseStatusException(
                        HttpStatus.UNPROCESSABLE_ENTITY,
                        "Configured model artifact root does not exist or is not a directory."
                );
            }

            Path root = configuredRoot.toRealPath();

            Path candidate = root.resolve(
                    entry.getArtifactRelativePath()
            ).normalize();

            if (!candidate.startsWith(root)
                    || !Files.isRegularFile(candidate)) {
                throw new ResponseStatusException(
                        HttpStatus.UNPROCESSABLE_ENTITY,
                        "Model artifact is missing or outside the configured artifact root."
                );
            }

            Path file = candidate.toRealPath();

            if (!file.startsWith(root)) {
                throw new ResponseStatusException(
                        HttpStatus.UNPROCESSABLE_ENTITY,
                        "Model artifact resolves outside the configured artifact root."
                );
            }

            String actual = sha256(file);

            if (!actual.equalsIgnoreCase(entry.getArtifactSha256())) {
                throw new ResponseStatusException(
                        HttpStatus.UNPROCESSABLE_ENTITY,
                        "Model artifact SHA-256 does not match the registered checksum."
                );
            }

            entry.setArtifactVerifiedAt(Instant.now());

            registry.save(entry);

            record(
                    entry,
                    actor,
                    "ARTIFACT_VERIFIED",
                    "Artifact exists under configured root and SHA-256 matched."
            );

            return view(entry);

        } catch (ResponseStatusException ex) {
            throw ex;

        } catch (Exception ex) {
            throw new ResponseStatusException(
                    HttpStatus.INTERNAL_SERVER_ERROR,
                    "Could not verify model artifact.",
                    ex
            );
        }
    }

    @Transactional
    public Map<String, Object> approve(
            String email,
            Long id,
            String note
    ) {

        User actor = actor(email);
        ModelRegistryEntry entry = get(id);

        if (entry.getStatus() != ModelRegistryStatus.CANDIDATE) {
            throw conflict("Only candidate versions can be approved.");
        }

        if (entry.getArtifactVerifiedAt() == null) {
            throw conflict("Verify the model artifact before approval.");
        }

        if (entry.getComparisonId() == null) {
            throw conflict(
                    "A linked baseline/candidate comparison is required before approval."
            );
        }

        ModelVersionComparison comparison = comparisons.findById(
                entry.getComparisonId()
        ).orElseThrow(() -> notFound("Linked comparison not found."));

        if (!Objects.equals(
                comparison.getCandidateReport().getId(),
                entry.getEvaluationReportId()
        )) {
            throw conflict(
                    "Comparison candidate report does not match the registered evaluation report."
            );
        }

        Map<String, Object> metrics = parseComparison(
                comparison.getComparisonJson()
        );

        int base = number(metrics.get("baselineSampleCount"));
        int candidate = number(metrics.get("candidateSampleCount"));

        if (base < MINIMUM_SAMPLES_PER_VERSION
                || candidate < MINIMUM_SAMPLES_PER_VERSION
                || !Boolean.TRUE.equals(metrics.get("sampleThresholdMet"))) {

            throw new ResponseStatusException(
                    HttpStatus.CONFLICT,
                    "Approval blocked: minimum 30 reviewed samples per version have not been met. "
                            + "Current comparison guidance: "
                            + comparison.getDecisionGuidance()
            );
        }

        if (!"DESCRIPTIVE_COMPARISON_ONLY".equals(
                comparison.getComparisonStatus()
        ) || !"CANDIDATE_DIRECTIONALLY_BETTER".equals(
                comparison.getDecisionGuidance()
        )) {

            throw conflict(
                    "Approval blocked: comparison does not show a candidate directional improvement. "
                            + "This workflow does not claim statistical significance."
            );
        }

        entry.setStatus(ModelRegistryStatus.APPROVED);
        entry.setApprovedByUserId(actor.getId());
        entry.setApprovedAt(Instant.now());
        entry.setApprovalNote(note);

        registry.save(entry);

        record(
                entry,
                actor,
                "APPROVED",
                "Placement Cell approved using evaluation report "
                        + entry.getEvaluationReportId()
                        + " and comparison "
                        + entry.getComparisonId()
                        + ". Note: "
                        + note
        );

        return view(entry);
    }

    @Transactional
    public Map<String, Object> activate(String email, Long id) {

        User actor = actor(email);
        ModelRegistryEntry target = get(id);

        if (target.getStatus() != ModelRegistryStatus.APPROVED) {
            throw conflict(
                    "Only approved model versions can be activated."
            );
        }

        if (target.getArtifactVerifiedAt() == null) {
            throw conflict(
                    "Artifact verification is required before activation."
            );
        }

        revalidateArtifact(target);

        // Both filesystem integrity and Python metadata must be validated.
        validatePythonArtifactIfSupported(target);

        Optional<ModelRegistryEntry> current =
                registry.findFirstByTaskIgnoreCaseAndModelNameIgnoreCaseAndStatus(
                        target.getTask(),
                        target.getModelName(),
                        ModelRegistryStatus.ACTIVE
                );

        if (current.isPresent()
                && !current.get().getId().equals(target.getId())) {

            ModelRegistryEntry old = current.get();

            old.setStatus(ModelRegistryStatus.APPROVED);

            registry.save(old);

            record(
                    old,
                    actor,
                    "DEACTIVATED_FOR_REPLACEMENT",
                    "Replaced by registry entry " + target.getId()
            );
        }

        target.setStatus(ModelRegistryStatus.ACTIVE);

        registry.save(target);

        record(
                target,
                actor,
                "ACTIVATED",
                "Activated after filesystem checksum and Python artifact validation."
        );

        return view(target);
    }

    @Transactional
    public Map<String, Object> rollback(
            String email,
            Long targetId,
            String note
    ) {

        User actor = actor(email);
        ModelRegistryEntry target = get(targetId);

        if (target.getStatus() != ModelRegistryStatus.APPROVED) {
            throw conflict(
                    "Rollback target must be a previously approved version."
            );
        }

        if (target.getArtifactVerifiedAt() == null) {
            throw conflict(
                    "Rollback target artifact is not verified."
            );
        }

        revalidateArtifact(target);

        // Validate the exact target artifact before rollback.
        validatePythonArtifactIfSupported(target);

        Optional<ModelRegistryEntry> current =
                registry.findFirstByTaskIgnoreCaseAndModelNameIgnoreCaseAndStatus(
                        target.getTask(),
                        target.getModelName(),
                        ModelRegistryStatus.ACTIVE
                );

        if (current.isPresent()) {

            ModelRegistryEntry old = current.get();

            old.setStatus(ModelRegistryStatus.APPROVED);

            registry.save(old);

            record(
                    old,
                    actor,
                    "ROLLED_BACK_FROM",
                    "Rollback to registry entry "
                            + target.getId()
                            + ". "
                            + note
            );
        }

        target.setStatus(ModelRegistryStatus.ACTIVE);

        registry.save(target);

        record(
                target,
                actor,
                "ROLLBACK_ACTIVATED",
                "Rollback activated this previously approved version. "
                        + note
        );

        return view(target);
    }

    @Transactional
    public Map<String, Object> reject(
            String email,
            Long id,
            String note
    ) {

        User actor = actor(email);
        ModelRegistryEntry entry = get(id);

        if (entry.getStatus() == ModelRegistryStatus.ACTIVE) {
            throw conflict(
                    "Deactivate an active model before rejecting it."
            );
        }

        if (entry.getStatus() != ModelRegistryStatus.CANDIDATE
                && entry.getStatus() != ModelRegistryStatus.APPROVED) {
            throw conflict(
                    "Only candidate or approved versions can be rejected."
            );
        }

        entry.setStatus(ModelRegistryStatus.REJECTED);
        entry.setRejectionNote(note);

        registry.save(entry);

        record(entry, actor, "REJECTED", note);

        return view(entry);
    }

    @Transactional(readOnly = true)
    public List<Map<String, Object>> list() {

        return registry.findAllByOrderByCreatedAtDesc()
                .stream()
                .map(this::view)
                .toList();
    }

    @Transactional(readOnly = true)
    public Map<String, Object> active(String task, String modelName) {

        return registry
                .findFirstByTaskIgnoreCaseAndModelNameIgnoreCaseAndStatus(
                        task,
                        modelName,
                        ModelRegistryStatus.ACTIVE
                )
                .map(this::view)
                .orElseThrow(
                        () -> notFound(
                                "No active model version is registered for this task/model."
                        )
                );
    }

    @Transactional(readOnly = true)
    public List<Map<String, Object>> audit(Long id) {

        return audit.findAllByRegistryEntryIdOrderByCreatedAtDesc(id)
                .stream()
                .map(e -> Map.<String, Object>of(
                        "id", e.getId(),
                        "registryEntryId", e.getRegistryEntryId(),
                        "eventType", e.getEventType(),
                        "actorUserId", e.getActorUserId(),
                        "details", e.getDetails(),
                        "createdAt", e.getCreatedAt()
                ))
                .toList();
    }

    /**
     * Validate the shared artifact from the Python runtime before
     * switching the active model pointer.
     *
     * Python must return:
     * status = ready
     *
     * model:
     * registry_entry_id
     * task
     * model_name
     * model_version
     * artifact_sha256
     */
    private void validatePythonArtifactIfSupported(
            ModelRegistryEntry entry
    ) {

        if (!"role_recommendation_relevance".equalsIgnoreCase(
                entry.getTask()
        ) || !"onet_weighted_role_ranker".equalsIgnoreCase(
                entry.getModelName()
        )) {
            return;
        }

        Map<String, Object> reference = new LinkedHashMap<>();

        reference.put("registry_entry_id", entry.getId());
        reference.put("task", entry.getTask());
        reference.put("model_name", entry.getModelName());
        reference.put("model_version", entry.getModelVersion());
        reference.put(
                "artifact_relative_path",
                entry.getArtifactRelativePath()
        );
        reference.put("artifact_sha256", entry.getArtifactSha256());

        try {

            Map<?, ?> response =
                    aiServiceClient.validateActiveModel(reference);

            if (response == null
                    || !"ready".equalsIgnoreCase(
                    String.valueOf(response.get("status"))
            )) {

                throw new ResponseStatusException(
                        HttpStatus.SERVICE_UNAVAILABLE,
                        "Python AI service did not confirm active model readiness."
                );
            }

            Object modelObject = response.get("model");

            if (!(modelObject instanceof Map<?, ?> model)) {

                throw new ResponseStatusException(
                        HttpStatus.SERVICE_UNAVAILABLE,
                        "Python AI service returned invalid model metadata."
                );
            }

            // 1. Registry ID validation
            Object returnedRegistryId = model.get("registry_entry_id");

            boolean registryIdMatches =
                    entry.getId() != null
                            && returnedRegistryId instanceof Number
                            && ((Number) returnedRegistryId).longValue()
                            == entry.getId().longValue();

            // 2. Task validation
            boolean taskMatches =
                    entry.getTask() != null
                            && entry.getTask().equalsIgnoreCase(
                            Objects.toString(model.get("task"), "")
                    );

            // 3. Model name validation
            boolean modelNameMatches =
                    entry.getModelName() != null
                            && entry.getModelName().equalsIgnoreCase(
                            Objects.toString(
                                    model.get("model_name"),
                                    ""
                            )
                    );

            // 4. Model version validation
            boolean versionMatches =
                    entry.getModelVersion() != null
                            && entry.getModelVersion().equals(
                            Objects.toString(
                                    model.get("model_version"),
                                    ""
                            )
                    );

            // 5. Artifact checksum validation
            boolean checksumMatches =
                    entry.getArtifactSha256() != null
                            && entry.getArtifactSha256().equalsIgnoreCase(
                            Objects.toString(
                                    model.get("artifact_sha256"),
                                    ""
                            )
                    );

            if (!registryIdMatches
                    || !taskMatches
                    || !modelNameMatches
                    || !versionMatches
                    || !checksumMatches) {

                throw new ResponseStatusException(
                        HttpStatus.SERVICE_UNAVAILABLE,
                        "Python model metadata does not match the Spring "
                                + "model registry. Activation was blocked."
                );
            }

        } catch (ResponseStatusException ex) {

            throw ex;

        } catch (RuntimeException ex) {

            throw new ResponseStatusException(
                    HttpStatus.SERVICE_UNAVAILABLE,
                    "Python AI service could not validate the model artifact; "
                            + "activation was not performed.",
                    ex
            );
        }
    }

    /**
     * Re-check the file immediately before deployment.
     * Verification timestamps alone are staleable.
     */
    private void revalidateArtifact(ModelRegistryEntry entry) {

        try {

            Path configuredRoot = Paths.get(artifactRoot)
                    .toAbsolutePath()
                    .normalize();

            if (!Files.isDirectory(configuredRoot)) {
                throw conflict(
                        "Configured model artifact root is unavailable."
                );
            }

            Path root = configuredRoot.toRealPath();

            Path candidate = root.resolve(
                    entry.getArtifactRelativePath()
            ).normalize();

            if (!candidate.startsWith(root)
                    || !Files.isRegularFile(candidate)) {

                throw conflict(
                        "Model artifact is missing or outside the configured artifact root."
                );
            }

            Path file = candidate.toRealPath();

            if (!file.startsWith(root)
                    || !sha256(file).equalsIgnoreCase(
                    entry.getArtifactSha256()
            )) {

                throw conflict(
                        "Model artifact changed after verification; "
                                + "verify it again before deployment."
                );
            }

            entry.setArtifactVerifiedAt(Instant.now());

            registry.save(entry);

        } catch (ResponseStatusException ex) {

            throw ex;

        } catch (Exception ex) {

            throw new ResponseStatusException(
                    HttpStatus.UNPROCESSABLE_ENTITY,
                    "Could not revalidate model artifact before deployment.",
                    ex
            );
        }
    }

    private User actor(String email) {

        User user = users.findByEmail(email)
                .orElseThrow(
                        () -> new ResponseStatusException(
                                HttpStatus.UNAUTHORIZED,
                                "Authenticated account not found."
                        )
                );

        if (user.getAccountRole() != AccountRole.PLACEMENT_CELL) {

            throw new ResponseStatusException(
                    HttpStatus.FORBIDDEN,
                    "Only Placement Cell users can manage model deployment."
            );
        }

        return user;
    }

    private ModelRegistryEntry get(Long id) {

        return registry.findById(id)
                .orElseThrow(
                        () -> notFound("Model registry entry not found.")
                );
    }

    private void record(
            ModelRegistryEntry entry,
            User actor,
            String type,
            String details
    ) {

        audit.save(
                ModelDeploymentAuditEvent.builder()
                        .registryEntryId(entry.getId())
                        .task(entry.getTask())
                        .modelName(entry.getModelName())
                        .modelVersion(entry.getModelVersion())
                        .eventType(type)
                        .actorUserId(actor.getId())
                        .details(details)
                        .build()
        );
    }

    private Map<String, Object> view(ModelRegistryEntry entry) {

        Map<String, Object> result = new LinkedHashMap<>();

        result.put("registryEntryId", entry.getId());
        result.put("task", entry.getTask());
        result.put("modelName", entry.getModelName());
        result.put("modelVersion", entry.getModelVersion());
        result.put("evaluationReportId", entry.getEvaluationReportId());
        result.put("comparisonId", entry.getComparisonId());
        result.put("artifactRelativePath", entry.getArtifactRelativePath());
        result.put("artifactSha256", entry.getArtifactSha256());
        result.put(
                "artifactVerified",
                entry.getArtifactVerifiedAt() != null
        );
        result.put("artifactVerifiedAt", entry.getArtifactVerifiedAt());
        result.put("status", entry.getStatus());
        result.put("approvedByUserId", entry.getApprovedByUserId());
        result.put("approvedAt", entry.getApprovedAt());
        result.put("approvalNote", entry.getApprovalNote());
        result.put("rejectionNote", entry.getRejectionNote());
        result.put("createdAt", entry.getCreatedAt());
        result.put("updatedAt", entry.getUpdatedAt());

        return result;
    }

    private Map<String, Object> parseComparison(String json) {

        try {

            return mapper.readValue(
                    json,
                    new TypeReference<Map<String, Object>>() {
                    }
            );

        } catch (Exception ex) {

            throw new ResponseStatusException(
                    HttpStatus.UNPROCESSABLE_ENTITY,
                    "Comparison JSON is invalid."
            );
        }
    }

    private int number(Object value) {

        return value instanceof Number number
                ? number.intValue()
                : 0;
    }

    private String sha256(Path path) throws Exception {

        MessageDigest digest = MessageDigest.getInstance("SHA-256");

        try (InputStream input = Files.newInputStream(path)) {

            byte[] buffer = new byte[8192];

            int length;

            while ((length = input.read(buffer)) > 0) {
                digest.update(buffer, 0, length);
            }
        }

        return HexFormat.of().formatHex(digest.digest());
    }

    private void requireSame(
            String actual,
            String expected,
            String message
    ) {

        if (actual == null
                || expected == null
                || !actual.equalsIgnoreCase(expected)) {

            throw conflict(message);
        }
    }

    private ResponseStatusException notFound(String message) {

        return new ResponseStatusException(
                HttpStatus.NOT_FOUND,
                message
        );
    }

    private ResponseStatusException conflict(String message) {

        return new ResponseStatusException(
                HttpStatus.CONFLICT,
                message
        );
    }

    private ResponseStatusException badRequest(String message) {

        return new ResponseStatusException(
                HttpStatus.BAD_REQUEST,
                message
        );
    }
}
