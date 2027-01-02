package com.example.thrivya.dto.request;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import lombok.*;

@Getter
@Setter
@NoArgsConstructor
@AllArgsConstructor
@Builder
public class GenerateModelEvaluationReportRequest {

    @NotBlank
    @Size(max = 100)
    private String task;

    @Size(max = 100)
    private String modelName;

    @Size(max = 100)
    private String modelVersion;
}
