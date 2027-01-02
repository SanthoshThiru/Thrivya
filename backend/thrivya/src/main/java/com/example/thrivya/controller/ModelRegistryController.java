package com.example.thrivya.controller;

import com.example.thrivya.dto.request.RegisterModelVersionRequest;
import com.example.thrivya.dto.request.ModelRegistryDecisionRequest;
import com.example.thrivya.service.ModelRegistryService;
import com.example.thrivya.service.ActiveModelInferenceService;
import com.example.thrivya.service.AiServiceClient;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.security.core.Authentication;
import org.springframework.web.bind.annotation.*;
import java.util.List; import java.util.Map;

@RestController
@RequestMapping("/api/placement/ai/model-registry")
@RequiredArgsConstructor
@PreAuthorize("hasRole('PLACEMENT_CELL')")
public class ModelRegistryController {
    private final ModelRegistryService service;
    private final ActiveModelInferenceService activeModelInferenceService;
    private final AiServiceClient aiServiceClient;
    @PostMapping public Map<String,Object> register(Authentication auth,@Valid @RequestBody RegisterModelVersionRequest request){return service.register(auth.getName(),request);}
    @PostMapping("/{id}/verify-artifact") public Map<String,Object> verify(Authentication auth,@PathVariable Long id){return service.verifyArtifact(auth.getName(),id);}
    @PostMapping("/{id}/approve") public Map<String,Object> approve(Authentication auth,@PathVariable Long id,@Valid @RequestBody ModelRegistryDecisionRequest request){return service.approve(auth.getName(),id,request.getNote());}
    @PostMapping("/{id}/activate") public Map<String,Object> activate(Authentication auth,@PathVariable Long id){return service.activate(auth.getName(),id);}
    @PostMapping("/{id}/rollback") public Map<String,Object> rollback(Authentication auth,@PathVariable Long id,@Valid @RequestBody ModelRegistryDecisionRequest request){return service.rollback(auth.getName(),id,request.getNote());}
    @PostMapping("/{id}/reject") public Map<String,Object> reject(Authentication auth,@PathVariable Long id,@Valid @RequestBody ModelRegistryDecisionRequest request){return service.reject(auth.getName(),id,request.getNote());}
    @GetMapping public List<Map<String,Object>> list(){return service.list();}
    @GetMapping("/active") public Map<String,Object> active(@RequestParam String task,@RequestParam String modelName){return service.active(task,modelName);}
    @GetMapping("/active/validate") public Map<String,Object> validateActive(@RequestParam String task,@RequestParam String modelName){
        Map<String,Object> model = activeModelInferenceService.resolve(task, modelName);
        Map<String,Object> python = aiServiceClient.validateActiveModel(model);
        return Map.of("status", "ready", "activeModel", model, "aiServiceValidation", python);
    }
    @GetMapping("/{id}/audit") public List<Map<String,Object>> audit(@PathVariable Long id){return service.audit(id);}
}
