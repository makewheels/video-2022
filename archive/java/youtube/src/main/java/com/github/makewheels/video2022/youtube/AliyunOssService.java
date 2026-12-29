package com.github.makewheels.video2022.youtube;

import com.alibaba.fastjson.JSONObject;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import software.amazon.awssdk.auth.credentials.AwsSessionCredentials;
import software.amazon.awssdk.auth.credentials.StaticCredentialsProvider;
import software.amazon.awssdk.core.sync.RequestBody;
import software.amazon.awssdk.regions.Region;
import software.amazon.awssdk.services.s3.S3Client;
import software.amazon.awssdk.services.s3.S3Configuration;
import software.amazon.awssdk.services.s3.model.PutObjectRequest;

import java.io.File;
import java.net.URI;

@Service
@Slf4j
public class AliyunOssService {

    private static String s3EndpointUrl(String endpoint) {
        String host = endpoint == null ? "" : endpoint.trim();
        int scheme = host.indexOf("://");
        if (scheme >= 0) {
            host = host.substring(scheme + 3);
        }
        while (host.endsWith("/")) {
            host = host.substring(0, host.length() - 1);
        }
        if (!host.startsWith("s3.")) {
            host = host.startsWith("oss-") ? "s3." + host : "s3." + host;
        }
        return "https://" + host;
    }

    public S3Client getStsClient(String endpoint, String accessKeyId, String secretKey, String sessionToken) {
        return S3Client.builder()
                .endpointOverride(URI.create(s3EndpointUrl(endpoint)))
                .region(Region.of("cn-beijing"))
                .credentialsProvider(StaticCredentialsProvider.create(
                        AwsSessionCredentials.create(accessKeyId, secretKey, sessionToken)))
                .serviceConfiguration(S3Configuration.builder().pathStyleAccessEnabled(false).build())
                .build();
    }

    public void upload(File file, JSONObject credentials) {
        String bucket = credentials.getString("bucket");
        String endpoint = credentials.getString("endpoint");
        String accessKeyId = credentials.getString("accessKeyId");
        String secretKey = credentials.getString("secretKey");
        String sessionToken = credentials.getString("sessionToken");
        String key = credentials.getString("key");

        log.info("开始上传对象存储（S3 协议），key = " + key);
        try (S3Client client = getStsClient(endpoint, accessKeyId, secretKey, sessionToken)) {
            client.putObject(PutObjectRequest.builder().bucket(bucket).key(key).build(),
                    RequestBody.fromFile(file));
        }
        log.info("上传对象存储完成 key = " + key);
    }
}
