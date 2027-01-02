
package com.example.thrivya.service;

import com.example.thrivya.model.ModelRegistryEntry;
import com.example.thrivya.repository.*;
import com.fasterxml.jackson.databind.ObjectMapper;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;

import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import org.springframework.web.server.ResponseStatusException;

import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.util.HashMap;
import java.util.Map;
import java.util.function.Consumer;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.anyMap;
import static org.mockito.Mockito.when;

@ExtendWith(MockitoExtension.class)
class ModelRegistryServiceTest {

    private static final Long REGISTRY_ID = 42L;

    private static final String TASK =
            "role_recommendation_relevance";

    private static final String MODEL_NAME =
            "onet_weighted_role_ranker";

    private static final String MODEL_VERSION =
            "test-version-1";

    private static final String SHA256 =
            "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

    @Mock
    private UserRepository users;

    @Mock
    private ModelEvaluationReportRepository reports;

    @Mock
    private ModelVersionComparisonRepository comparisons;

    @Mock
    private ModelRegistryEntryRepository registry;

    @Mock
    private ModelDeploymentAuditEventRepository audit;

    @Mock
    private ObjectMapper mapper;

    @Mock
    private AiServiceClient aiServiceClient;

    @InjectMocks
    private ModelRegistryService service;

    private ModelRegistryEntry createEntry() {
        return ModelRegistryEntry.builder()
                .id(REGISTRY_ID)
                .task(TASK)
                .modelName(MODEL_NAME)
                .modelVersion(MODEL_VERSION)
                .evaluationReportId(1L)
                .artifactRelativePath("test-model.json")
                .artifactSha256(SHA256)
                .build();
    }

    private Map<String, Object> createValidModelMetadata() {
        Map<String, Object> model = new HashMap<>();

        model.put("registry_entry_id", REGISTRY_ID);
        model.put("task", TASK);
        model.put("model_name", MODEL_NAME);
        model.put("model_version", MODEL_VERSION);
        model.put("artifact_sha256", SHA256);

        return model;
    }

    private Map<String, Object> createPythonResponse(
            Map<String, Object> model
    ) {
        Map<String, Object> response = new HashMap<>();

        response.put("status", "ready");
        response.put("model", model);

        return response;
    }

    private void invokeValidation() throws Exception {

        Method method = ModelRegistryService.class.getDeclaredMethod(
                "validatePythonArtifactIfSupported",
                ModelRegistryEntry.class
        );

        method.setAccessible(true);

        try {
            method.invoke(service, createEntry());

        } catch (InvocationTargetException ex) {

            Throwable cause = ex.getCause();

            if (cause instanceof RuntimeException runtimeException) {
                throw runtimeException;
            }

            throw ex;
        }
    }

    private void assertMetadataMismatchRejected(
            Consumer<Map<String, Object>> mutation
    ) throws Exception {

        Map<String, Object> model = createValidModelMetadata();

        mutation.accept(model);

        when(aiServiceClient.validateActiveModel(anyMap()))
                .thenReturn(createPythonResponse(model));

        ResponseStatusException exception = assertThrows(
                ResponseStatusException.class,
                this::invokeValidation
        );

        assertEquals(
                503,
                exception.getStatusCode().value()
        );

        assertTrue(
                exception.getReason().contains(
                        "Python model metadata does not match"
                )
        );
    }

    @Test
    void rejectsIncorrectRegistryId() throws Exception {

        assertMetadataMismatchRejected(
                model -> model.put("registry_entry_id", 999L)
        );
    }

    @Test
    void rejectsIncorrectTask() throws Exception {

        assertMetadataMismatchRejected(
                model -> model.put("task", "different_task")
        );
    }

    @Test
    void rejectsIncorrectModelName() throws Exception {

        assertMetadataMismatchRejected(
                model -> model.put("model_name", "different_model")
        );
    }

    @Test
    void rejectsIncorrectModelVersion() throws Exception {

        assertMetadataMismatchRejected(
                model -> model.put("model_version", "different-version")
        );
    }

    @Test
    void rejectsIncorrectArtifactChecksum() throws Exception {

        assertMetadataMismatchRejected(
                model -> model.put(
                        "artifact_sha256",
                        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
                )
        );
    }

    @Test
    void acceptsMatchingPythonMetadata() throws Exception {

        Map<String, Object> model = createValidModelMetadata();

        when(aiServiceClient.validateActiveModel(anyMap()))
                .thenReturn(createPythonResponse(model));

        assertDoesNotThrow(this::invokeValidation);
    }
}
