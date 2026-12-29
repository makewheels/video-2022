package com.github.makewheels.video2022.oss.model;

/** Object ACL values used by legacy code. */
public enum CannedAccessControlList {
    Private("private"),
    PublicRead("public-read"),
    PublicReadWrite("public-read-write"),
    Default("default");

    private final String value;

    CannedAccessControlList(String value) {
        this.value = value;
    }

    @Override
    public String toString() {
        return value;
    }

    public static CannedAccessControlList parse(String value) {
        if (value != null) {
            for (CannedAccessControlList item : values()) {
                if (item.value.equalsIgnoreCase(value) || item.name().equalsIgnoreCase(value)) {
                    return item;
                }
            }
        }
        throw new IllegalArgumentException("Unknown ACL: " + value);
    }
}
