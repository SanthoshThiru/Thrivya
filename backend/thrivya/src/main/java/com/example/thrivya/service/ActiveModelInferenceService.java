package com.example.thrivya.service;

import com.example.thrivya.model.ModelRegistryEntry;
import com.example.thrivya.model.ModelRegistryStatus;
import com.example.thrivya.repository.ModelRegistryEntryRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

import java.io.InputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.security.MessageDigest;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.Map;

/** Resolves the database-controlled active pointer and verifies its artifact on every inference boundary. */
@Service
@RequiredArgsConstructor
public class ActiveModelInferenceService {
    private final ModelRegistryEntryRepository registry;

    @Value("${thrivya.models.artifact-root:./model-artifacts}")
    private String artifactRoot;

    public Map<String, Object> resolve(String task, String modelName) {
        ModelRegistryEntry entry = registry
                .findFirstByTaskIgnoreCaseAndModelNameIgnoreCaseAndStatus(task, modelName, ModelRegistryStatus.ACTIVE)
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE,
                        "No approved active model is available for task '" + task + "' and model '" + modelName + "'."));
        if (entry.getArtifactVerifiedAt() == null) {
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "Active model has no verified artifact.");
        }
        try {
            Path root = Paths.get(artifactRoot).toAbsolutePath().normalize().toRealPath();
            Path candidate = root.resolve(entry.getArtifactRelativePath()).normalize();
            if (!candidate.startsWith(root) || !Files.isRegularFile(candidate)) {
                throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "Active model artifact is missing or outside the configured root.");
            }
            Path file = candidate.toRealPath();
            if (!file.startsWith(root) || !sha256(file).equalsIgnoreCase(entry.getArtifactSha256())) {
                throw new ResponseStatusException(HttpStatus.CONFLICT, "Active model artifact checksum no longer matches the registry.");
            }
            Map<String, Object> result = new LinkedHashMap<>();
            result.put("registry_entry_id", entry.getId());
            result.put("task", entry.getTask());
            result.put("model_name", entry.getModelName());
            result.put("model_version", entry.getModelVersion());
            result.put("artifact_relative_path", entry.getArtifactRelativePath());
            result.put("artifact_sha256", entry.getArtifactSha256());
            return result;
        } catch (ResponseStatusException ex) {
            throw ex;
        } catch (Exception ex) {
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "Could not resolve active model artifact.", ex);
        }
    }

    private String sha256(Path file) throws Exception {
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        try (InputStream input = Files.newInputStream(file)) {
            byte[] buffer = new byte[8192];
            int read;
            while ((read = input.read(buffer)) > 0) digest.update(buffer, 0, read);
        }
        return HexFormat.of().formatHex(digest.digest());
    }
}
