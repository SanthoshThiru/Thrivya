package com.example.thrivya.service;

import com.example.thrivya.dto.request.GenerateModelEvaluationReportRequest;
import com.example.thrivya.model.*;
import com.example.thrivya.repository.*;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

import java.util.*;
import java.util.stream.Collectors;

@Service
@RequiredArgsConstructor
public class ModelEvaluationReportService {

    private static final int TOP_K = 5;
    private static final int LOW_SAMPLE_THRESHOLD = 30;

    private final UserRepository userRepository;
    private final ValidatedTrainingLabelRepository labelRepository;
    private final ModelEvaluationReportRepository reportRepository;
    private final ObjectMapper objectMapper;

    @Transactional
    public Map<String, Object> generate(
            String authenticatedEmail,
            GenerateModelEvaluationReportRequest request
    ) {
        User generator = userRepository.findByEmail(authenticatedEmail)
                .orElseThrow(() -> new ResponseStatusException(
                        HttpStatus.UNAUTHORIZED, "Authenticated account not found."
                ));
        if (generator.getAccountRole() != AccountRole.PLACEMENT_CELL) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN,
                    "Only Placement Cell users can generate model evaluation reports.");
        }

        String task = request.getTask().trim();
        List<ValidatedTrainingLabel> labels = labelRepository.findAllByOrderByValidatedAtDesc()
                .stream()
                .filter(label -> label.getTask().equalsIgnoreCase(task))
                .filter(label -> isBlank(request.getModelName())
                        || label.getPrediction().getModelName().equalsIgnoreCase(request.getModelName().trim()))
                .filter(label -> isBlank(request.getModelVersion())
                        || label.getPrediction().getModelVersion().equalsIgnoreCase(request.getModelVersion().trim()))
                .toList();

        if (labels.isEmpty()) {
            throw new ResponseStatusException(HttpStatus.UNPROCESSABLE_ENTITY,
                    "No approved training labels were found for the requested task/model filters.");
        }

        Set<String> modelVersions = labels.stream()
                .map(label -> label.getPrediction().getModelName() + "::" + label.getPrediction().getModelVersion())
                .collect(Collectors.toSet());
        if (modelVersions.size() != 1) {
            throw new ResponseStatusException(HttpStatus.CONFLICT,
                    "The task has labels from multiple model versions. Specify modelName and modelVersion to evaluate one version at a time.");
        }

        AiPredictionRecord firstPrediction = labels.get(0).getPrediction();
        Map<String, Object> metrics = buildMetrics(task, labels);
        int sampleCount = labels.size();
        String status = determineStatus(task, sampleCount, metrics);
        String notes = buildNotes(task, sampleCount, status);

        String metricsJson;
        try {
            metricsJson = objectMapper.writeValueAsString(metrics);
        } catch (JsonProcessingException exception) {
            throw new ResponseStatusException(HttpStatus.INTERNAL_SERVER_ERROR,
                    "Could not serialize model evaluation metrics.");
        }

        ModelEvaluationReport report = reportRepository.save(ModelEvaluationReport.builder()
                .task(task)
                .modelName(firstPrediction.getModelName())
                .modelVersion(firstPrediction.getModelVersion())
                .datasetName(firstPrediction.getDatasetName())
                .sampleCount(sampleCount)
                .evaluationStatus(status)
                .metricsJson(metricsJson)
                .evaluationNotes(notes)
                .generatedBy(generator)
                .build());

        return toResponse(report);
    }

    @Transactional(readOnly = true)
    public List<Map<String, Object>> listReports() {
        return reportRepository.findAllByOrderByCreatedAtDesc().stream()
                .map(this::toResponse)
                .toList();
    }

    @Transactional(readOnly = true)
    public Map<String, Object> getReport(Long reportId) {
        ModelEvaluationReport report = reportRepository.findById(reportId)
                .orElseThrow(() -> new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "Model evaluation report not found."
                ));
        return toResponse(report);
    }

    private Map<String, Object> buildMetrics(String task, List<ValidatedTrainingLabel> labels) {
        Map<String, Object> metrics = new LinkedHashMap<>();
        Map<String, Long> distribution = labels.stream().collect(Collectors.groupingBy(
                label -> label.getLabelValue().toUpperCase(Locale.ROOT),
                TreeMap::new,
                Collectors.counting()
        ));
        metrics.put("labelDistribution", distribution);
        metrics.put("totalReviewedLabels", labels.size());

        if ("role_recommendation_relevance".equalsIgnoreCase(task)) {
            int relevant = 0;
            int partiallyRelevant = 0;
            int notRelevant = 0;
            int relevantFoundAtTop5 = 0;
            double reciprocalRankSum = 0.0;
            double relevantRankSum = 0.0;

            for (ValidatedTrainingLabel label : labels) {
                String value = label.getLabelValue().toUpperCase(Locale.ROOT);
                if ("RELEVANT".equals(value)) relevant++;
                else if ("PARTIALLY_RELEVANT".equals(value)) partiallyRelevant++;
                else if ("NOT_RELEVANT".equals(value)) notRelevant++;

                if (!"RELEVANT".equals(value)) continue;
                String judgedRecommendation = readSelectedRecommendation(label.getLabelPayload());
                if (judgedRecommendation == null) continue;
                int rank = findRank(label.getPrediction().getPredictedLabel(), judgedRecommendation);
                if (rank > 0 && rank <= TOP_K) {
                    relevantFoundAtTop5++;
                    reciprocalRankSum += 1.0 / rank;
                    relevantRankSum += rank;
                }
            }

            metrics.put("relevantLabelCount", relevant);
            metrics.put("partiallyRelevantLabelCount", partiallyRelevant);
            metrics.put("notRelevantLabelCount", notRelevant);
            metrics.put("topK", TOP_K);
            metrics.put("relevantJudgementsFoundInTopK", relevantFoundAtTop5);
            metrics.put("relevantJudgementRecallAt5", relevant == 0 ? null : round((double) relevantFoundAtTop5 / relevant));
            metrics.put("meanReciprocalRankForRelevantJudgements", relevant == 0 ? null : round(reciprocalRankSum / relevant));
            metrics.put("meanRankForRelevantJudgements", relevantFoundAtTop5 == 0 ? null : round(relevantRankSum / relevantFoundAtTop5));
            metrics.put("metricScope", "Human-reviewed relevance of selected recommendations against the stored ranked recommendation list. Unjudged recommendations are not assumed irrelevant.");
        } else {
            metrics.put("metricScope", "Descriptive validated-label distribution only. Prediction outputs are not yet aligned to the same target labels, so accuracy, precision, recall and F1 are intentionally not calculated.");
        }
        return metrics;
    }

    private String readSelectedRecommendation(String payload) {
        try {
            JsonNode root = objectMapper.readTree(payload);
            JsonNode selected = root.get("selectedRecommendation");
            return selected == null || selected.isNull() || selected.asText().isBlank()
                    ? null : selected.asText().trim();
        } catch (Exception ignored) {
            return null;
        }
    }

    private int findRank(String predictedLabel, String selectedRecommendation) {
        if (predictedLabel == null || predictedLabel.isBlank()) return -1;
        String target = normalize(selectedRecommendation);
        String[] ranked = predictedLabel.split("\\s*\\|\\s*");
        for (int i = 0; i < ranked.length; i++) {
            if (normalize(ranked[i]).equals(target)) return i + 1;
        }
        return -1;
    }

    private String normalize(String value) {
        return value == null ? "" : value.trim().replaceAll("\\s+", " ").toLowerCase(Locale.ROOT);
    }

    private String determineStatus(String task, int sampleCount, Map<String, Object> metrics) {
        if (!"role_recommendation_relevance".equalsIgnoreCase(task)) {
            return "DESCRIPTIVE_ONLY_NO_ALIGNED_PREDICTION_METRIC";
        }
        if (sampleCount < LOW_SAMPLE_THRESHOLD) return "LIMITED_SAMPLE_REVIEW_METRICS";
        return "REVIEW_METRICS_AVAILABLE";
    }

    private String buildNotes(String task, int sampleCount, String status) {
        if ("role_recommendation_relevance".equalsIgnoreCase(task)) {
            return "Computed ranking review metrics from approved human relevance labels. " +
                    "Only judged recommendations are evaluated; unjudged items are not treated as negative. " +
                    "This report is descriptive and is not a hiring-probability estimate. Sample count: " + sampleCount +
                    ". Status: " + status + ".";
        }
        return "Validated-label counts and class distribution are recorded. Accuracy, precision, recall and F1 are withheld because this task's stored prediction output is not yet aligned to the validated label target. Sample count: " + sampleCount + ". Status: " + status + ".";
    }

    private Map<String, Object> toResponse(ModelEvaluationReport report) {
        Map<String, Object> item = new LinkedHashMap<>();
        item.put("reportId", report.getId());
        item.put("task", report.getTask());
        item.put("modelName", report.getModelName());
        item.put("modelVersion", report.getModelVersion());
        item.put("datasetName", report.getDatasetName());
        item.put("sampleCount", report.getSampleCount());
        item.put("evaluationStatus", report.getEvaluationStatus());
        item.put("metrics", parseMetrics(report.getMetricsJson()));
        item.put("evaluationNotes", report.getEvaluationNotes());
        item.put("createdAt", report.getCreatedAt());
        return item;
    }

    private Object parseMetrics(String json) {
        try {
            return objectMapper.readValue(json, Map.class);
        } catch (Exception ignored) {
            return Map.of("error", "Stored metrics could not be parsed.");
        }
    }

    private double round(double value) {
        return Math.round(value * 10000.0) / 10000.0;
    }

    private boolean isBlank(String value) {
        return value == null || value.isBlank();
    }
}
