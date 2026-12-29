import { S3Client } from '@aws-sdk/client-s3';
import { Upload } from '@aws-sdk/lib-storage';
import type { UploadCredentials } from '../types';

export function s3Endpoint(endpoint: string): string {
  const value = endpoint.trim();
  const url = new URL(value.includes('://') ? value : 'https://' + value);
  if (url.hostname.startsWith('oss-')) url.hostname = 's3.' + url.hostname;
  return url.href;
}

export async function uploadToS3(
  creds: UploadCredentials,
  file: File | Blob,
  onProgress?: (percent: number) => void,
): Promise<void> {
  const client = new S3Client({
    endpoint: s3Endpoint(creds.endpoint),
    region: creds.region ?? 'cn-beijing',
    forcePathStyle: false,
    requestChecksumCalculation: 'WHEN_REQUIRED',
    credentials: {
      accessKeyId: creds.accessKeyId,
      secretAccessKey: creds.secretKey,
      sessionToken: creds.sessionToken,
    },
  });
  const upload = new Upload({
    client,
    params: { Bucket: creds.bucket, Key: creds.key, Body: file },
    queueSize: 2,
  });
  if (onProgress && file.size > 0) {
    upload.on('httpUploadProgress', (progress) => {
      const loaded = progress.loaded ?? 0;
      onProgress(Math.min(100, Math.round((loaded * 100) / file.size)));
    });
  }
  try {
    await upload.done();
  } finally {
    client.destroy();
  }
}
