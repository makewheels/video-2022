package com.github.makewheels.video2022.oss.service;

import cn.hutool.core.util.IdUtil;
import cn.hutool.http.HttpUtil;
import com.alibaba.fastjson.JSONObject;
import com.aliyuncs.DefaultAcsClient;
import com.aliyuncs.auth.sts.AssumeRoleRequest;
import com.aliyuncs.auth.sts.AssumeRoleResponse;
import com.aliyuncs.exceptions.ClientException;
import com.aliyuncs.profile.DefaultProfile;
import com.aliyuncs.profile.IClientProfile;
import com.github.makewheels.video2022.oss.model.CannedAccessControlList;
import com.github.makewheels.video2022.oss.model.OSSObject;
import com.github.makewheels.video2022.oss.model.OSSObjectSummary;
import com.github.makewheels.video2022.oss.model.ObjectMetadata;
import com.github.makewheels.video2022.oss.model.StorageClass;
import lombok.Getter;
import lombok.extern.slf4j.Slf4j;
import org.apache.commons.lang3.exception.ExceptionUtils;
import software.amazon.awssdk.auth.credentials.AwsBasicCredentials;
import software.amazon.awssdk.auth.credentials.StaticCredentialsProvider;
import software.amazon.awssdk.core.ResponseInputStream;
import software.amazon.awssdk.regions.Region;
import software.amazon.awssdk.services.s3.S3Client;
import software.amazon.awssdk.services.s3.S3Configuration;
import software.amazon.awssdk.services.s3.model.CopyObjectRequest;
import software.amazon.awssdk.services.s3.model.DeleteObjectRequest;
import software.amazon.awssdk.services.s3.model.GetObjectRequest;
import software.amazon.awssdk.services.s3.model.GetObjectResponse;
import software.amazon.awssdk.services.s3.model.HeadObjectRequest;
import software.amazon.awssdk.services.s3.model.ListObjectsV2Request;
import software.amazon.awssdk.services.s3.model.ListObjectsV2Response;
import software.amazon.awssdk.services.s3.model.MetadataDirective;
import software.amazon.awssdk.services.s3.model.NoSuchKeyException;
import software.amazon.awssdk.services.s3.model.ObjectCannedACL;
import software.amazon.awssdk.services.s3.model.PutObjectAclRequest;
import software.amazon.awssdk.services.s3.model.S3Exception;
import software.amazon.awssdk.services.s3.presigner.S3Presigner;
import software.amazon.awssdk.services.s3.presigner.model.GetObjectPresignRequest;
import software.amazon.awssdk.services.s3.presigner.model.PresignedGetObjectRequest;

import java.io.File;
import java.net.URI;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;

/**
 * 对象存储访问层：通过 S3 兼容协议（AWS SigV4）访问阿里云 OSS，保留原有方法名与模型类型。
 * 上传临时凭证仍由阿里云 STS 签发，客户端使用 STS 凭证访问 S3 兼容端点。
 */
@Slf4j
public class BaseOssService {
    protected static final String REGION = "cn-beijing";

    @Getter
    protected String bucket;
    protected String endpoint;
    protected String accessKeyId;
    protected String secretKey;

    protected S3Client ossClient;
    private S3Presigner presigner;

    protected String s3Host() {
        String host = endpoint == null ? "" : endpoint.trim();
        int scheme = host.indexOf("://");
        if (scheme >= 0) {
            host = host.substring(scheme + 3);
        }
        while (host.endsWith("/")) {
            host = host.substring(0, host.length() - 1);
        }
        if (host.startsWith("s3.")) {
            return host;
        }
        if (host.startsWith("oss-")) {
            return "s3." + host;
        }
        return "s3." + host;
    }

    protected URI s3EndpointUri() {
        return URI.create("https://" + s3Host());
    }

    /**
     * 获取client
     */
    protected S3Client getClient() {
        if (ossClient != null) {
            return ossClient;
        }
        synchronized (this) {
            if (ossClient == null) {
                ossClient = S3Client.builder()
                        .endpointOverride(s3EndpointUri())
                        .region(Region.of(REGION))
                        .credentialsProvider(StaticCredentialsProvider.create(
                                AwsBasicCredentials.create(accessKeyId, secretKey)))
                        .serviceConfiguration(S3Configuration.builder().pathStyleAccessEnabled(false).build())
                        .build();
            }
        }
        return ossClient;
    }

    protected S3Presigner getPresigner() {
        if (presigner == null) {
            synchronized (this) {
                if (presigner == null) {
                    presigner = S3Presigner.builder()
                            .endpointOverride(s3EndpointUri())
                            .region(Region.of(REGION))
                            .credentialsProvider(StaticCredentialsProvider.create(
                                    AwsBasicCredentials.create(accessKeyId, secretKey)))
                            .serviceConfiguration(S3Configuration.builder().pathStyleAccessEnabled(false).build())
                            .build();
                }
            }
        }
        return presigner;
    }

    /**
     * 获取临时上传凭证
     */
    public JSONObject generateUploadCredentials(String key) {
        DefaultProfile.addEndpoint("cn-beijing", "Sts", "sts.cn-beijing.aliyuncs.com");
        IClientProfile profile = DefaultProfile.getProfile("cn-beijing", accessKeyId, secretKey);
        DefaultAcsClient client = new DefaultAcsClient(profile);
        AssumeRoleRequest request = new AssumeRoleRequest();
        request.setRoleArn("acs:ram::1618784280874658:role/role-oss-video-2022");
        request.setRoleSessionName("roleSessionName-" + IdUtil.simpleUUID());
        request.setDurationSeconds(60 * 60 * 3L);
        AssumeRoleResponse response = null;
        try {
            response = client.getAcsResponse(request);
        } catch (ClientException e) {
            log.error(ExceptionUtils.getStackTrace(e));
        }

        JSONObject credentials = new JSONObject();
        credentials.put("bucket", bucket);
        credentials.put("key", key);
        // Legacy clients use the OSS endpoint directly. New clients derive the S3 host.
        credentials.put("endpoint", endpoint);
        if (response == null) return null;
        AssumeRoleResponse.Credentials responseCredentials = response.getCredentials();
        credentials.put("accessKeyId", responseCredentials.getAccessKeyId());
        credentials.put("secretKey", responseCredentials.getAccessKeySecret());
        credentials.put("sessionToken", responseCredentials.getSecurityToken());
        credentials.put("expiration", responseCredentials.getExpiration());
        return credentials;
    }

    /**
     * 判断object是否存在
     */
    public boolean doesObjectExist(String key) {
        try {
            getClient().headObject(HeadObjectRequest.builder().bucket(bucket).key(key).build());
            return true;
        } catch (NoSuchKeyException e) {
            return false;
        } catch (S3Exception e) {
            if (e.statusCode() == 404) {
                return false;
            }
            log.warn("对象存在性检查失败 key = {}, status = {}, message = {}", key, e.statusCode(), e.getMessage());
            return false;
        }
    }

    /**
     * 获取单个文件
     */
    public OSSObject getObject(String key) {
        ResponseInputStream<GetObjectResponse> stream = getClient().getObject(
                GetObjectRequest.builder().bucket(bucket).key(key).build());
        GetObjectResponse response = stream.response();
        ObjectMetadata metadata = new ObjectMetadata();
        metadata.setContentLength(response.contentLength() == null ? 0 : response.contentLength());
        metadata.setETag(response.eTag());
        metadata.setContentType(response.contentType());
        if (response.lastModified() != null) {
            metadata.setLastModified(Date.from(response.lastModified()));
        }
        metadata.setObjectStorageClass(normalizeStorageClass(response.storageClassAsString()));
        OSSObject object = new OSSObject();
        object.setKey(key);
        object.setObjectMetadata(metadata);
        object.setObjectContent(stream);
        return object;
    }

    private StorageClass normalizeStorageClass(String value) {
        if (value == null || value.isEmpty()) {
            return StorageClass.Standard;
        }
        return switch (value.toUpperCase()) {
            case "STANDARD", "STANDARD_IA" -> value.toUpperCase().equals("STANDARD_IA")
                    ? StorageClass.IA : StorageClass.Standard;
            case "GLACIER", "GLACIER_IR", "ARCHIVE" -> StorageClass.Archive;
            case "DEEP_ARCHIVE", "COLDARCHIVE" -> StorageClass.ColdArchive;
            default -> StorageClass.Standard;
        };
    }

    /**
     * 按照prefix查找，分页遍历，列举所有文件
     */
    public List<OSSObjectSummary> listAllObjects(String prefix) {
        log.info("S3兼容OSS列举所有文件，请求prefix = " + prefix);
        List<OSSObjectSummary> objects = new ArrayList<>();
        String nextContinuationToken = null;
        while (true) {
            ListObjectsV2Request.Builder builder = ListObjectsV2Request.builder()
                    .bucket(bucket).prefix(prefix).maxKeys(1000);
            if (nextContinuationToken != null && !nextContinuationToken.isEmpty()) {
                builder.continuationToken(nextContinuationToken);
            }
            ListObjectsV2Response response = getClient().listObjectsV2(builder.build());
            for (software.amazon.awssdk.services.s3.model.S3Object item : response.contents()) {
                OSSObjectSummary summary = new OSSObjectSummary();
                summary.setKey(item.key());
                summary.setSize(item.size() == null ? 0 : item.size());
                summary.setETag(item.eTag());
                if (item.lastModified() != null) {
                    summary.setLastModified(Date.from(item.lastModified()));
                }
                summary.setStorageClass(item.storageClassAsString());
                objects.add(summary);
            }
            if (!Boolean.TRUE.equals(response.isTruncated())) {
                break;
            }
            nextContinuationToken = response.nextContinuationToken();
            if (nextContinuationToken == null || nextContinuationToken.isEmpty()) {
                break;
            }
        }
        log.info("S3兼容OSS列举所有文件，返回objects.size() = " + objects.size());
        return objects;
    }

    /**
     * 删除文件
     */
    public void deleteObject(String key) {
        log.info("S3兼容OSS删除文件: key = " + key);
        getClient().deleteObject(DeleteObjectRequest.builder().bucket(bucket).key(key).build());
    }

    /**
     * 预签名下载文件
     */
    public String generatePresignedUrl(String key, Duration duration) {
        GetObjectRequest getObjectRequest = GetObjectRequest.builder().bucket(bucket).key(key).build();
        GetObjectPresignRequest presignRequest = GetObjectPresignRequest.builder()
                .signatureDuration(duration).getObjectRequest(getObjectRequest).build();
        PresignedGetObjectRequest presigned = getPresigner().presignGetObject(presignRequest);
        return presigned.url().toString();
    }

    /**
     * 获取临时下载链接
     */
    private String getTempDownloadUrl(String key) {
        return this.generatePresignedUrl(key, Duration.ofHours(1));
    }

    /**
     * 下载文件
     */
    public void downloadFile(String key, File file) {
        log.info("S3兼容OSS下载文件: key = {}, file = {}", key, file.getAbsolutePath());
        HttpUtil.downloadFile(this.getTempDownloadUrl(key), file);
    }

    /**
     * 获取文件内容
     */
    public String getObjectContent(String key) {
        log.info("S3兼容OSS获取文件内容: key = {}", key);
        return HttpUtil.get(this.getTempDownloadUrl(key));
    }

    /**
     * 设置对象权限
     */
    public void setObjectAcl(String key, CannedAccessControlList cannedAccessControlList) {
        log.info("S3兼容OSS设置对象权限, key = {}, cannedAccessControlList = {}", key, cannedAccessControlList);
        getClient().putObjectAcl(PutObjectAclRequest.builder()
                .bucket(bucket).key(key).acl(ObjectCannedACL.fromValue(cannedAccessControlList.toString())).build());
    }

    /**
     * 改变object存储类型，通过覆盖key实现
     */
    public void changeObjectStorageClass(String key, StorageClass storageClass) {
        log.info("S3兼容OSS改变object存储类型, key = {}, storageClass = {}", key, storageClass);
        software.amazon.awssdk.services.s3.model.StorageClass awsClass =
                software.amazon.awssdk.services.s3.model.StorageClass.STANDARD;
        if (storageClass == StorageClass.IA) {
            awsClass = software.amazon.awssdk.services.s3.model.StorageClass.STANDARD_IA;
        } else if (storageClass == StorageClass.Archive) {
            awsClass = software.amazon.awssdk.services.s3.model.StorageClass.GLACIER;
        } else if (storageClass == StorageClass.ColdArchive) {
            awsClass = software.amazon.awssdk.services.s3.model.StorageClass.DEEP_ARCHIVE;
        }
        CopyObjectRequest request = CopyObjectRequest.builder()
                .bucket(bucket).key(key).copySource(bucket + "/" + key)
                .metadataDirective(MetadataDirective.COPY).storageClass(awsClass).build();
        getClient().copyObject(request);
    }
}
