package com.example.thrivya.dto.request;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import lombok.Getter; import lombok.Setter;

@Getter @Setter
public class RegisterModelVersionRequest {
    @NotBlank @Size(max=100) private String task;
    @NotBlank @Size(max=100) private String modelName;
    @NotBlank @Size(max=160) private String modelVersion;
    @NotNull private Long evaluationReportId;
    private Long comparisonId;
    @NotBlank @Size(max=500) private String artifactRelativePath;
    @NotBlank @Pattern(regexp="(?i)[a-f0-9]{64}", message="artifactSha256 must be a 64-character SHA-256 hex digest") private String artifactSha256;
}
