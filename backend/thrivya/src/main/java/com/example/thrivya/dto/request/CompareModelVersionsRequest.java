package com.example.thrivya.dto.request;

import jakarta.validation.constraints.NotNull;
import lombok.*;

@Getter
@Setter
@NoArgsConstructor
@AllArgsConstructor
@Builder
public class CompareModelVersionsRequest {

    @NotNull
    private Long baselineReportId;

    @NotNull
    private Long candidateReportId;
}
