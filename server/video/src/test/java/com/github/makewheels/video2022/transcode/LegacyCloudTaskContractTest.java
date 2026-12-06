package com.github.makewheels.video2022.transcode;

import cn.hutool.http.HttpRequest;
import cn.hutool.http.HttpResponse;
import cn.hutool.http.HttpUtil;
import com.alibaba.fastjson.JSON;
import com.alibaba.fastjson.JSONArray;
import com.alibaba.fastjson.JSONObject;
import com.github.makewheels.video2022.system.environment.EnvironmentService;
import com.github.makewheels.video2022.transcode.cloudfunction.CloudFunctionTranscodeService;
import com.github.makewheels.video2022.transcode.contants.TranscodeProvider;
import com.github.makewheels.video2022.transcode.factory.AliyunCfTranscodeImpl;
import com.github.makewheels.video2022.transcode.task.FcTask;
import com.github.makewheels.video2022.video.VideoRepository;
import org.bson.Document;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.MediaType;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;

import java.nio.charset.StandardCharsets;
import java.util.Date;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

class LegacyCloudTaskContractTest extends CloudTaskContractSupport {
    @Autowired private TranscodeRepository transcodes;
    @Autowired private VideoRepository videos;
    @Autowired private AliyunCfTranscodeImpl legacyCf;

    private void legacySubmit(boolean failure) {
        EnvironmentService original = (EnvironmentService) ReflectionTestUtils.getField(legacyCf, "environmentService");
        EnvironmentService environment = mock(EnvironmentService.class);
        when(environment.getCallbackUrl(anyString())).thenAnswer(invocation -> "https://example.invalid" + invocation.getArgument(0));
        ReflectionTestUtils.setField(legacyCf, "environmentService", environment);
        when(cloudFunctionTranscodeService.transcode(anyString(), anyString(), anyString(), anyString(), anyString(),
                anyString(), anyInt(), anyInt(), anyString(), anyString(), anyString(), anyString())).thenAnswer(invocation -> {
            String jobId = invocation.getArgument(4);
            assertTrue(jobId.matches("[0-9]{16,20}")); generated.put(jobId, "<generated-legacy-job>");
            JSONObject call = new JSONObject(true);
            List<String> names = List.of("inputKey", "outputDir", "videoId", "transcodeId", "jobId", "resolution",
                    "width", "height", "videoCodec", "audioCodec", "quality", "callbackUrl");
            call.put("kind", "legacy.cf.submit");
            for (int index = 0; index < names.size(); index++) call.put(names.get(index), invocation.getArgument(index));
            call.put("atSend", state()); calls.add(call);
            if (failure) throw new IllegalStateException("synthetic legacy submit failure");
            return "fixture-legacy-response";
        });
        try {
            legacyCf.transcode(videos.getById("fixture-video"), transcodes.getById("fixture-transcode"));
        } finally {
            ReflectionTestUtils.setField(legacyCf, "environmentService", original);
        }
    }

    private String legacyWire() {
        CloudFunctionTranscodeService service = new CloudFunctionTranscodeService();
        ReflectionTestUtils.setField(service, "bucket", "fixture-bucket");
        ReflectionTestUtils.setField(service, "endpoint", "https://oss.example.invalid");
        HttpRequest request = mock(HttpRequest.class);
        HttpResponse response = mock(HttpResponse.class);
        when(request.body(anyString())).thenAnswer(invocation -> {
            calls.add(new JSONObject(Map.of("kind", "legacy.cf.body", "payload", JSON.parseObject(invocation.getArgument(0)))));
            return request;
        });
        when(request.header(anyString(), anyString())).thenAnswer(invocation -> {
            calls.add(new JSONObject(Map.of("kind", "legacy.cf.header", "name", invocation.getArgument(0),
                    "value", invocation.getArgument(1)))); return request;
        });
        when(request.execute()).thenReturn(response);
        when(response.header("X-Fc-Request-Id")).thenReturn("fixture-request");
        when(response.body()).thenReturn("fixture-legacy-response");
        try (var http = mockStatic(HttpUtil.class)) {
            http.when(() -> HttpUtil.createPost(anyString())).thenAnswer(invocation -> {
                calls.add(new JSONObject(Map.of("kind", "legacy.cf.url", "url", invocation.getArgument(0))));
                return request;
            });
            return service.transcode("fixture/raw/source.mp4", BASE, "fixture-video", "fixture-transcode",
                    "fixture-job", "720p", 1280, 720, "h264", "aac", "keep", "https://example.invalid/callback");
        }
    }

    private JSONObject recordCf(MockMvc mvc, String scenario) throws Exception {
        startCase(TranscodeProvider.ALIYUN_CLOUD_FUNCTION);
        if ("null-job-on-record".equals(scenario)) mongoTemplate.getCollection("transcode")
                .updateOne(new Document("_id", "fixture-transcode"), new Document("$set", new Document("jobId", null)));
        if ("handler-error".equals(scenario)) {
            doAnswer(invocation -> {
                calls.add(new JSONObject(Map.of("kind", "register.legacy", "atDispatch", state())));
                throw new IllegalStateException("synthetic legacy registration failure");
            }).when(registrations).onTranscodeFinish(any());
        }
        JSONObject row = begin("legacy-cf-" + scenario);
        row.put("errorClass", null);
        try {
            if (scenario.startsWith("submit")) legacySubmit("submit-error".equals(scenario));
            else if ("wire".equals(scenario)) row.put("returned", legacyWire());
            else {
                JSONObject body = new JSONObject(true);
                if (!"missing-job".equals(scenario)) body.put("jobId",
                        "null-job-on-record".equals(scenario) ? null
                                : "unknown-job".equals(scenario) ? "another-job" : "fixture-legacy-job");
                row.put("input", body);
                JSONArray results = new JSONArray();
                for (int repeat = 0; repeat < ("duplicate".equals(scenario) ? 2 : 1); repeat++) {
                    var request = post("/transcode/aliyunCloudFunctionTranscodeCallback")
                            .contentType(MediaType.APPLICATION_JSON).characterEncoding("UTF-8")
                            .content(JSON.toJSONString(body, com.alibaba.fastjson.serializer.SerializerFeature.WriteMapNullValue));
                    if (!"secret-missing".equals(scenario)) {
                        request.header("X-Callback-Secret", "secret-wrong".equals(scenario) ? "wrong-fixture" : SECRET);
                    }
                    var response = mvc.perform(request).andReturn().getResponse();
                    String text = response.getContentAsString(StandardCharsets.UTF_8);
                    JSONObject result = new JSONObject(true);
                    result.put("status", response.getStatus()); result.put("contentType", response.getContentType());
                    result.put("body", text.isEmpty() ? null : JSON.parse(text)); results.add(result);
                }
                row.put("responses", results);
            }
        } catch (RuntimeException failure) {
            row.put("errorClass", failure.getClass().getName());
        }
        if ("duplicate".equals(scenario)) {
            assertEquals(2, calls.stream().filter(call -> "register.legacy".equals(call.getString("kind"))).count());
        }
        return end(row);
    }

    @Test
    void legacyCloudFunctionCallbacksKeepTypedBsonPartialWritesAndDispatchOrder() throws Exception {
        MockMvc mvc = mvc();
        try {
            JSONArray cases = new JSONArray();
            for (String scenario : List.of("submit", "submit-error", "wire", "valid", "duplicate",
                    "secret-missing", "secret-wrong", "missing-job", "unknown-job", "null-job-on-record", "handler-error")) {
                cases.add(recordCf(mvc, scenario));
            }
            contract("legacy", cases);
        } finally {
            cleanDatabase();
        }
    }
}
