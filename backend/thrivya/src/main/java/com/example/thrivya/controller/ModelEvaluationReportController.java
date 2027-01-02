package com.example.thrivya.controller;

import com.example.thrivya.dto.request.GenerateModelEvaluationReportRequest;
import com.example.thrivya.service.ModelEvaluationReportService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.security.core.Authentication;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/placement/ai/evaluation-reports")
@RequiredArgsConstructor
@PreAuthorize("hasRole('PLACEMENT_CELL')")
public class ModelEvaluationReportController {

    private final ModelEvaluationReportService reportService;

    @PostMapping("/generate")
    public Map<String, Object> generate(
            Authentication authentication,
            @Valid @RequestBody GenerateModelEvaluationReportRequest request
    ) {
        return reportService.generate(authentication.getName(), request);
    }

    @GetMapping
    public List<Map<String, Object>> listReports() {
        return reportService.listReports();
    }

    @GetMapping("/{reportId}")
    public Map<String, Object> getReport(@PathVariable Long reportId) {
        return reportService.getReport(reportId);
    }
}
