package com.github.makewheels.video2022.oss;

import com.github.makewheels.video2022.oss.model.CannedAccessControlList;
import com.github.makewheels.video2022.oss.model.OSSObject;
import com.github.makewheels.video2022.oss.model.OSSObjectSummary;
import com.github.makewheels.video2022.oss.model.StorageClass;
import com.github.makewheels.video2022.oss.service.BaseOssService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.InjectMocks;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.test.util.ReflectionTestUtils;
import software.amazon.awssdk.core.ResponseInputStream;
import software.amazon.awssdk.services.s3.S3Client;
import software.amazon.awssdk.services.s3.model.CopyObjectRequest;
import software.amazon.awssdk.services.s3.model.DeleteObjectRequest;
import software.amazon.awssdk.services.s3.model.GetObjectRequest;
import software.amazon.awssdk.services.s3.model.GetObjectResponse;
import software.amazon.awssdk.services.s3.model.HeadObjectRequest;
import software.amazon.awssdk.services.s3.model.ListObjectsV2Request;
import software.amazon.awssdk.services.s3.model.ListObjectsV2Response;
import software.amazon.awssdk.services.s3.model.NoSuchKeyException;
import software.amazon.awssdk.services.s3.model.ObjectCannedACL;
import software.amazon.awssdk.services.s3.model.PutObjectAclRequest;
import software.amazon.awssdk.services.s3.model.S3Object;
import software.amazon.awssdk.services.s3.presigner.S3Presigner;
import software.amazon.awssdk.services.s3.presigner.model.GetObjectPresignRequest;
import software.amazon.awssdk.services.s3.presigner.model.PresignedGetObjectRequest;

import java.net.URL;
import java.time.Duration;
import java.time.Instant;
import java.util.Date;
import java.util.List;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

@ExtendWith(MockitoExtension.class)
class OssServiceTest {

    @InjectMocks
    private BaseOssService ossService;

    private S3Client mockClient;
    private S3Presigner mockPresigner;

    @BeforeEach
    void setUp() {
        mockClient = mock(S3Client.class);
        mockPresigner = mock(S3Presigner.class);
        ReflectionTestUtils.setField(ossService, "ossClient", mockClient);
        ReflectionTestUtils.setField(ossService, "presigner", mockPresigner);
        ReflectionTestUtils.setField(ossService, "bucket", "test-video-bucket");
        ReflectionTestUtils.setField(ossService, "endpoint", "s3.oss-cn-beijing.aliyuncs.com");
        ReflectionTestUtils.setField(ossService, "accessKeyId", "test-ak");
        ReflectionTestUtils.setField(ossService, "secretKey", "test-sk");
    }

    @Test
    void doesObjectExist_exists_shouldReturnTrue() {
        when(mockClient.headObject(any(HeadObjectRequest.class))).thenReturn(null);
        assertTrue(ossService.doesObjectExist("videos/raw/test.mp4"));
        ArgumentCaptor<HeadObjectRequest> captor = ArgumentCaptor.forClass(HeadObjectRequest.class);
        verify(mockClient).headObject(captor.capture());
        assertEquals("test-video-bucket", captor.getValue().bucket());
        assertEquals("videos/raw/test.mp4", captor.getValue().key());
    }

    @Test
    void doesObjectExist_notExists_shouldReturnFalse() {
        when(mockClient.headObject(any(HeadObjectRequest.class)))
                .thenThrow(NoSuchKeyException.builder().statusCode(404).build());
        assertFalse(ossService.doesObjectExist("nonexistent.mp4"));
    }

    @Test
    void getObject_shouldReturnMetadataAndStream() throws Exception {
        GetObjectResponse response = GetObjectResponse.builder()
                .contentLength(12L).eTag("etag-1").contentType("video/mp4")
                .lastModified(Instant.parse("2026-01-01T00:00:00Z"))
                .storageClass("STANDARD").build();
        @SuppressWarnings("unchecked")
        ResponseInputStream<GetObjectResponse> stream = mock(ResponseInputStream.class);
        when(stream.response()).thenReturn(response);
        when(mockClient.getObject(any(GetObjectRequest.class))).thenReturn(stream);

        OSSObject result = ossService.getObject("videos/raw/test.mp4");

        assertEquals("videos/raw/test.mp4", result.getKey());
        assertEquals(12L, result.getObjectMetadata().getContentLength());
        assertEquals("etag-1", result.getObjectMetadata().getETag());
        assertEquals(StorageClass.Standard, result.getObjectMetadata().getObjectStorageClass());
        ArgumentCaptor<GetObjectRequest> captor = ArgumentCaptor.forClass(GetObjectRequest.class);
        verify(mockClient).getObject(captor.capture());
        assertEquals("test-video-bucket", captor.getValue().bucket());
        result.close();
    }

    @Test
    void generatePresignedUrl_shouldReturnSignedUrl() throws Exception {
        URL fakeUrl = new URL("https://test-video-bucket.s3.oss-cn-beijing.aliyuncs.com/test.mp4?X-Amz-Signature=abc");
        PresignedGetObjectRequest presigned = mock(PresignedGetObjectRequest.class);
        when(presigned.url()).thenReturn(fakeUrl);
        when(mockPresigner.presignGetObject(any(GetObjectPresignRequest.class))).thenReturn(presigned);

        String result = ossService.generatePresignedUrl("test.mp4", Duration.ofHours(1));

        assertTrue(result.contains("test-video-bucket"));
        assertTrue(result.contains("test.mp4"));
        ArgumentCaptor<GetObjectPresignRequest> captor = ArgumentCaptor.forClass(GetObjectPresignRequest.class);
        verify(mockPresigner).presignGetObject(captor.capture());
        assertEquals(Duration.ofHours(1), captor.getValue().signatureDuration());
    }

    @Test
    void listAllObjects_multiplePages_shouldPaginateUntilDone() {
        ListObjectsV2Response firstPage = ListObjectsV2Response.builder()
                .contents(S3Object.builder().key("file1.ts").size(1L).build(),
                        S3Object.builder().key("file2.ts").size(2L).build())
                .isTruncated(true).nextContinuationToken("token-page2").build();
        ListObjectsV2Response secondPage = ListObjectsV2Response.builder()
                .contents(S3Object.builder().key("file3.ts").size(3L).build())
                .isTruncated(false).build();
        when(mockClient.listObjectsV2(any(ListObjectsV2Request.class))).thenReturn(firstPage, secondPage);

        List<OSSObjectSummary> objects = ossService.listAllObjects("prefix/");

        assertEquals(3, objects.size());
        assertEquals("file3.ts", objects.get(2).getKey());
        ArgumentCaptor<ListObjectsV2Request> captor = ArgumentCaptor.forClass(ListObjectsV2Request.class);
        verify(mockClient, times(2)).listObjectsV2(captor.capture());
        assertNull(captor.getAllValues().get(0).continuationToken());
        assertEquals("token-page2", captor.getAllValues().get(1).continuationToken());
    }

    @Test
    void listAllObjects_emptyResult_shouldReturnEmptyList() {
        when(mockClient.listObjectsV2(any(ListObjectsV2Request.class)))
                .thenReturn(ListObjectsV2Response.builder().isTruncated(false).build());
        assertTrue(ossService.listAllObjects("empty-prefix/").isEmpty());
    }

    @Test
    void deleteObject_shouldDelegate() {
        ossService.deleteObject("videos/raw/delete-me.mp4");
        ArgumentCaptor<DeleteObjectRequest> captor = ArgumentCaptor.forClass(DeleteObjectRequest.class);
        verify(mockClient).deleteObject(captor.capture());
        assertEquals("test-video-bucket", captor.getValue().bucket());
        assertEquals("videos/raw/delete-me.mp4", captor.getValue().key());
    }

    @Test
    void setObjectAcl_shouldPassCannedAcl() {
        ossService.setObjectAcl("videos/raw/test.mp4", CannedAccessControlList.PublicRead);
        ArgumentCaptor<PutObjectAclRequest> captor = ArgumentCaptor.forClass(PutObjectAclRequest.class);
        verify(mockClient).putObjectAcl(captor.capture());
        assertEquals("test-video-bucket", captor.getValue().bucket());
        assertEquals("videos/raw/test.mp4", captor.getValue().key());
        assertEquals(ObjectCannedACL.PUBLIC_READ, captor.getValue().acl());
    }

    @Test
    void changeObjectStorageClass_shouldCopyWithinBucket() {
        ossService.changeObjectStorageClass("videos/raw/test.mp4", StorageClass.IA);
        ArgumentCaptor<CopyObjectRequest> captor = ArgumentCaptor.forClass(CopyObjectRequest.class);
        verify(mockClient).copyObject(captor.capture());
        CopyObjectRequest request = captor.getValue();
        assertEquals("test-video-bucket", request.bucket());
        assertEquals("videos/raw/test.mp4", request.key());
        assertEquals("test-video-bucket/videos/raw/test.mp4", request.copySource());
        assertEquals(software.amazon.awssdk.services.s3.model.StorageClass.STANDARD_IA, request.storageClass());
    }

    @Test
    void endpointNormalization_acceptsOssHost() {
        ReflectionTestUtils.setField(ossService, "endpoint", "oss-cn-beijing.aliyuncs.com");
        assertEquals("https://s3.oss-cn-beijing.aliyuncs.com",
                ReflectionTestUtils.invokeMethod(ossService, "s3EndpointUri").toString());
    }
}
