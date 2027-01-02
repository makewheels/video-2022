import { useEffect } from 'react';
import { useParams } from 'react-router-dom';

export default function ShareRedirectPage() {
  const { shortCode } = useParams<{ shortCode: string }>();

  useEffect(() => {
    // 站内导航也由服务端解析播放 ID 并记录点击。
    if (shortCode) window.location.replace('/share/s/' + encodeURIComponent(shortCode));
  }, [shortCode]);

  return <div>跳转中...</div>;
}
