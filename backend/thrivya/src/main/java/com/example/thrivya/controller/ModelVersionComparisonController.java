package com.example.thrivya.controller;

import com.example.thrivya.dto.request.CompareModelVersionsRequest;
import com.example.thrivya.service.ModelVersionComparisonService;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.security.core.Authentication;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/placement/ai/model-version-comparisons")
@RequiredArgsConstructor
@PreAuthorize("hasRole('PLACEMENT_CELL')")
public class ModelVersionComparisonController {

    private final ModelVersionComparisonService comparisonService;

    @PostMapping
    public Map<String, Object> compare(
            Authentication authentication,
            @Valid @RequestBody CompareModelVersionsRequest request
    ) {
        return comparisonService.compare(authentication.getName(), request);
    }

    @GetMapping
    public List<Map<String, Object>> listComparisons() {
        return comparisonService.listComparisons();
    }

    @GetMapping("/{comparisonId}")
    public Map<String, Object> getComparison(@PathVariable Long comparisonId) {
        return comparisonService.getComparison(comparisonId);
    }
}
