import { Upload } from '@aws-sdk/lib-storage';
import { expect, it, vi } from 'vitest';
import { s3Endpoint, uploadToS3 } from './s3Upload';

it('constructs an SDK upload for a small file without contacting OSS', async () => {
  const done = vi.spyOn(Upload.prototype, 'done').mockRejectedValue(new Error('offline'));
  try {
    await expect(uploadToS3({
      endpoint: 'https://s3.oss-cn-beijing.aliyuncs.com', bucket: 'test-bucket',
      key: 'video.mp4', accessKeyId: 'test', secretKey: 'test', sessionToken: 'test',
    }, new Blob(['small']))).rejects.toThrow('offline');
    expect(done).toHaveBeenCalledOnce();
  } finally {
    done.mockRestore();
  }
});

it.each(['oss-cn-beijing.aliyuncs.com', 'https://oss-cn-beijing.aliyuncs.com',
  'https://s3.oss-cn-beijing.aliyuncs.com'])('normalizes %s exactly once', endpoint => {
  expect(s3Endpoint(endpoint)).toBe('https://s3.oss-cn-beijing.aliyuncs.com/');
});
