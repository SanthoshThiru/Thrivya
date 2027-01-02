package com.example.thrivya.service;

import com.example.thrivya.dto.request.CompareModelVersionsRequest;
import com.example.thrivya.model.AccountRole;
import com.example.thrivya.model.ModelEvaluationReport;
import com.example.thrivya.model.ModelVersionComparison;
import com.example.thrivya.model.User;
import com.example.thrivya.repository.ModelEvaluationReportRepository;
import com.example.thrivya.repository.ModelVersionComparisonRepository;
import com.example.thrivya.repository.UserRepository;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

import java.util.*;

@Service
@RequiredArgsConstructor
public class ModelVersionComparisonService {

    private static final int MINIMUM_COMPARISON_SAMPLE_COUNT = 30;

    private static final Map<String, String> METRIC_DIRECTIONS = Map.of(
            "relevantJudgementRecallAt5", "HIGHER_IS_BETTER",
            "meanReciprocalRankForRelevantJudgements", "HIGHER_IS_BETTER",
            "meanRankForRelevantJudgements", "LOWER_IS_BETTER"
    );

    private final UserRepository userRepository;
    private final ModelEvaluationReportRepository reportRepository;
    private final ModelVersionComparisonRepository comparisonRepository;
    private final ObjectMapper objectMapper;

    @Transactional
    public Map<String, Object> compare(
            String authenticatedEmail,
            CompareModelVersionsRequest request
    ) {
        User actor = userRepository.findByEmail(authenticatedEmail)
                .orElseThrow(() -> new ResponseStatusException(
                        HttpStatus.UNAUTHORIZED, "Authenticated account not found."
                ));

        if (actor.getAccountRole() != AccountRole.PLACEMENT_CELL) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN,
                    "Only Placement Cell users can compare model versions.");
        }

        if (Objects.equals(request.getBaselineReportId(), request.getCandidateReportId())) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                    "Baseline and candidate report IDs must be different.");
        }

        ModelEvaluationReport baseline = reportRepository.findById(request.getBaselineReportId())
                .orElseThrow(() -> new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "Baseline evaluation report not found."
                ));
        ModelEvaluationReport candidate = reportRepository.findById(request.getCandidateReportId())
                .orElseThrow(() -> new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "Candidate evaluation report not found."
                ));

        validateReports(baseline, candidate);

        Map<String, Object> baselineMetrics = parseMetrics(baseline.getMetricsJson());
        Map<String, Object> candidateMetrics = parseMetrics(candidate.getMetricsJson());
        Map<String, Object> comparison = buildComparison(baseline, candidate,
                baselineMetrics, candidateMetrics);

        int baselineSamples = baseline.getSampleCount() == null ? 0 : baseline.getSampleCount();
        int candidateSamples = candidate.getSampleCount() == null ? 0 : candidate.getSampleCount();
        boolean sufficientSamples = baselineSamples >= MINIMUM_COMPARISON_SAMPLE_COUNT
                && candidateSamples >= MINIMUM_COMPARISON_SAMPLE_COUNT;

        String status = sufficientSamples
                ? "DESCRIPTIVE_COMPARISON_ONLY"
                : "LIMITED_SAMPLE_COMPARISON";

        String guidance = sufficientSamples
                ? determineDirectionalGuidance(comparison)
                : "INSUFFICIENT_EVIDENCE";

        comparison.put("minimumSampleCountPerVersion", MINIMUM_COMPARISON_SAMPLE_COUNT);
        comparison.put("baselineSampleCount", baselineSamples);
        comparison.put("candidateSampleCount", candidateSamples);
        comparison.put("sampleThresholdMet", sufficientSamples);
        comparison.put("statisticalSignificanceTested", false);
        comparison.put("interpretation",
                "This is a descriptive comparison of stored aggregate metrics. It does not establish statistical significance, causal improvement, or permission to deploy the candidate model.");

        String comparisonJson;
        try {
            comparisonJson = objectMapper.writeValueAsString(comparison);
        } catch (Exception exception) {
            throw new ResponseStatusException(HttpStatus.INTERNAL_SERVER_ERROR,
                    "Could not serialize model version comparison.");
        }

        ModelVersionComparison saved = comparisonRepository.save(ModelVersionComparison.builder()
                .baselineReport(baseline)
                .candidateReport(candidate)
                .task(baseline.getTask())
                .modelName(baseline.getModelName())
                .comparisonStatus(status)
                .decisionGuidance(guidance)
                .comparisonJson(comparisonJson)
                .comparedBy(actor)
                .build());

        return toResponse(saved);
    }

    @Transactional(readOnly = true)
    public List<Map<String, Object>> listComparisons() {
        return comparisonRepository.findAllByOrderByCreatedAtDesc().stream()
                .map(this::toResponse)
                .toList();
    }

    @Transactional(readOnly = true)
    public Map<String, Object> getComparison(Long comparisonId) {
        ModelVersionComparison comparison = comparisonRepository.findById(comparisonId)
                .orElseThrow(() -> new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "Model version comparison not found."
                ));
        return toResponse(comparison);
    }

    private void validateReports(ModelEvaluationReport baseline, ModelEvaluationReport candidate) {
        if (!baseline.getTask().equalsIgnoreCase(candidate.getTask())) {
            throw new ResponseStatusException(HttpStatus.CONFLICT,
                    "Reports must belong to the same evaluation task.");
        }
        if (!baseline.getModelName().equalsIgnoreCase(candidate.getModelName())) {
            throw new ResponseStatusException(HttpStatus.CONFLICT,
                    "Reports must belong to the same model name.");
        }
        if (Objects.equals(normalizeNullable(baseline.getDatasetName()),
                normalizeNullable(candidate.getDatasetName())) == false) {
            throw new ResponseStatusException(HttpStatus.CONFLICT,
                    "Reports must use the same dataset name to be compared.");
        }
        if (baseline.getModelVersion().equalsIgnoreCase(candidate.getModelVersion())) {
            throw new ResponseStatusException(HttpStatus.CONFLICT,
                    "Reports must represent different model versions.");
        }
    }

    private Map<String, Object> buildComparison(
            ModelEvaluationReport baseline,
            ModelEvaluationReport candidate,
            Map<String, Object> baselineMetrics,
            Map<String, Object> candidateMetrics
    ) {
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("baseline", reportSummary(baseline));
        result.put("candidate", reportSummary(candidate));

        Map<String, Object> metricResults = new LinkedHashMap<>();
        int candidateWins = 0;
        int baselineWins = 0;
        int ties = 0;

        for (Map.Entry<String, String> metric : METRIC_DIRECTIONS.entrySet()) {
            Double baselineValue = numericValue(baselineMetrics.get(metric.getKey()));
            Double candidateValue = numericValue(candidateMetrics.get(metric.getKey()));
            if (baselineValue == null || candidateValue == null) {
                continue;
            }

            double delta = round(candidateValue - baselineValue);
            String direction = metric.getValue();
            String outcome;
            if (Math.abs(delta) < 0.0000001) {
                outcome = "NO_CHANGE";
                ties++;
            } else {
                boolean candidateImproved = "HIGHER_IS_BETTER".equals(direction)
                        ? delta > 0 : delta < 0;
                if (candidateImproved) {
                    outcome = "CANDIDATE_IMPROVED";
                    candidateWins++;
                } else {
                    outcome = "BASELINE_BETTER";
                    baselineWins++;
                }
            }

            Map<String, Object> values = new LinkedHashMap<>();
            values.put("baselineValue", baselineValue);
            values.put("candidateValue", candidateValue);
            values.put("candidateMinusBaseline", delta);
            values.put("direction", direction);
            values.put("outcome", outcome);
            metricResults.put(metric.getKey(), values);
        }

        if (metricResults.isEmpty()) {
            throw new ResponseStatusException(HttpStatus.UNPROCESSABLE_ENTITY,
                    "The selected reports do not contain any common supported numeric evaluation metrics.");
        }

        result.put("metricComparisons", metricResults);
        result.put("candidateImprovedMetricCount", candidateWins);
        result.put("baselineBetterMetricCount", baselineWins);
        result.put("unchangedMetricCount", ties);
        return result;
    }

    private String determineDirectionalGuidance(Map<String, Object> comparison) {
        int candidateWins = (Integer) comparison.get("candidateImprovedMetricCount");
        int baselineWins = (Integer) comparison.get("baselineBetterMetricCount");
        if (candidateWins > 0 && baselineWins == 0) return "CANDIDATE_DIRECTIONALLY_BETTER";
        if (baselineWins > 0 && candidateWins == 0) return "BASELINE_DIRECTIONALLY_BETTER";
        if (candidateWins == 0 && baselineWins == 0) return "NO_DIRECTIONAL_DIFFERENCE";
        return "MIXED_METRIC_RESULTS";
    }

    private Map<String, Object> reportSummary(ModelEvaluationReport report) {
        Map<String, Object> summary = new LinkedHashMap<>();
        summary.put("reportId", report.getId());
        summary.put("modelName", report.getModelName());
        summary.put("modelVersion", report.getModelVersion());
        summary.put("datasetName", report.getDatasetName());
        summary.put("sampleCount", report.getSampleCount());
        summary.put("evaluationStatus", report.getEvaluationStatus());
        return summary;
    }

    private Map<String, Object> toResponse(ModelVersionComparison comparison) {
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("comparisonId", comparison.getId());
        result.put("task", comparison.getTask());
        result.put("modelName", comparison.getModelName());
        result.put("comparisonStatus", comparison.getComparisonStatus());
        result.put("decisionGuidance", comparison.getDecisionGuidance());
        try {
            result.put("comparison", objectMapper.readValue(
                    comparison.getComparisonJson(), new TypeReference<Map<String, Object>>() {}));
        } catch (Exception exception) {
            result.put("comparison", Map.of("error", "Stored comparison could not be parsed."));
        }
        result.put("comparedByUserId", comparison.getComparedBy().getId());
        result.put("createdAt", comparison.getCreatedAt());
        return result;
    }

    private Map<String, Object> parseMetrics(String json) {
        try {
            return objectMapper.readValue(json, new TypeReference<Map<String, Object>>() {});
        } catch (Exception exception) {
            throw new ResponseStatusException(HttpStatus.UNPROCESSABLE_ENTITY,
                    "An evaluation report contains unreadable metrics JSON.");
        }
    }

    private Double numericValue(Object value) {
        if (value instanceof Number number) return number.doubleValue();
        return null;
    }

    private String normalizeNullable(String value) {
        return value == null ? null : value.trim().toLowerCase(Locale.ROOT);
    }

    private double round(double value) {
        return Math.round(value * 10000.0) / 10000.0;
    }
}
