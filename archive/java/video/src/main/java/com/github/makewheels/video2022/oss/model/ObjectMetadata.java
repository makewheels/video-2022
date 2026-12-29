package com.github.makewheels.video2022.oss.model;

import java.util.Date;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;

/** Minimal object metadata formerly provided by the OSS SDK. */
public class ObjectMetadata {
    private final Map<String, Object> headers = new HashMap<>();
    private long contentLength;
    private String contentType;
    private Date lastModified;
    private StorageClass objectStorageClass = StorageClass.Standard;

    public long getContentLength() {
        return contentLength;
    }

    public void setContentLength(long contentLength) {
        this.contentLength = contentLength;
    }

    public String getContentType() {
        return contentType;
    }

    public void setContentType(String contentType) {
        this.contentType = contentType;
    }

    public Date getLastModified() {
        return lastModified;
    }

    public void setLastModified(Date lastModified) {
        this.lastModified = lastModified;
    }

    public String getETag() {
        Object value = findHeader("etag");
        return value == null ? null : String.valueOf(value);
    }

    public void setETag(String etag) {
        headers.put("etag", etag);
    }

    public StorageClass getObjectStorageClass() {
        return objectStorageClass;
    }

    public void setObjectStorageClass(StorageClass objectStorageClass) {
        this.objectStorageClass = objectStorageClass == null ? StorageClass.Standard : objectStorageClass;
    }

    public void setHeader(String name, Object value) {
        headers.put(name.toLowerCase(Locale.ROOT), value);
        if ("etag".equalsIgnoreCase(name) && value != null) {
            headers.put("etag", value);
        } else if ("x-oss-storage-class".equalsIgnoreCase(name) && value != null) {
            this.objectStorageClass = StorageClass.parse(String.valueOf(value));
        } else if ("content-length".equalsIgnoreCase(name) && value != null) {
            this.contentLength = Long.parseLong(String.valueOf(value));
        }
    }

    private Object findHeader(String lowerName) {
        for (Map.Entry<String, Object> entry : headers.entrySet()) {
            if (entry.getKey().equalsIgnoreCase(lowerName)) {
                return entry.getValue();
            }
        }
        return null;
    }
}
