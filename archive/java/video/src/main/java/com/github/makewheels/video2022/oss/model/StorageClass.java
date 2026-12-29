package com.github.makewheels.video2022.oss.model;

/** Storage classes used by legacy file records. */
public enum StorageClass {
    Standard("Standard"),
    IA("IA"),
    Archive("Archive"),
    ColdArchive("ColdArchive");

    private final String value;

    StorageClass(String value) {
        this.value = value;
    }

    @Override
    public String toString() {
        return value;
    }

    public static StorageClass parse(String value) {
        if (value != null) {
            for (StorageClass item : values()) {
                if (item.value.equalsIgnoreCase(value) || item.name().equalsIgnoreCase(value)) {
                    return item;
                }
            }
        }
        throw new IllegalArgumentException("Unknown storage class: " + value);
    }
}
