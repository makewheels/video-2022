package com.github.makewheels.video2022.watch.play;

import com.alibaba.fastjson.JSON;
import com.alibaba.fastjson.JSONObject;
import jakarta.annotation.PreDestroy;
import lombok.extern.slf4j.Slf4j;
import org.apache.commons.lang3.StringUtils;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.regex.Pattern;
import java.util.stream.Collectors;
import java.util.stream.Stream;

@Component
@Slf4j
public class FeishuWatchNotifier {
    private static final String API = "https://open.feishu.cn/open-apis/";
    private static final DateTimeFormatter BEIJING = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss")
            .withZone(ZoneId.of("Asia/Shanghai"));
    private static final Pattern SENSITIVE = Pattern.compile(
            "(?i)bearer\\s+|(?:token|secret|authorization|cookie|signature|api[_-]?key)\\s*[\"']?\\s*[:=]|"
                    + "https?://|eyJ[\\w-]+\\.[\\w-]+\\.|(?:t-|u-|a-)[a-z0-9_-]{24,}");
    private final String appId;
    private final String secret;
    private final String chatId;
    private final HttpClient client;
    private final ThreadPoolExecutor worker = new ThreadPoolExecutor(1, 1, 30, TimeUnit.SECONDS,
            new ArrayBlockingQueue<>(64), Thread.ofPlatform().daemon().name("watch-notify").factory());

    @Autowired
    public FeishuWatchNotifier(@Value("${VIDEO_FEISHU_APP_ID:}") String appId,
                               @Value("${VIDEO_FEISHU_APP_SECRET:}") String secret,
                               @Value("${VIDEO_FEISHU_CHAT_ID:}") String chatId) {
        this(appId, secret, chatId, HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(1)).build());
    }

    FeishuWatchNotifier(String appId, String secret, String chatId, HttpClient client) {
        this.appId = appId;
        this.secret = secret;
        this.chatId = chatId;
        this.client = client;
    }

    @PreDestroy
    void close() {
        worker.shutdownNow();
        client.shutdownNow();
    }

    private static String clean(String value) {
        if (StringUtils.isBlank(value)) {
            return "未知";
        }
        if (SENSITIVE.matcher(value).find()) {
            return "[已隐藏]";
        }
        return StringUtils.left(value.replaceAll("[\\p{C}\\p{Z}]+", " ").strip(), 512)
                .replace('<', '＜').replace('>', '＞').replace('@', '＠');
    }

    private static Map<String, String> plain(String text) {
        return Map.of("tag", "plain_text", "content", text);
    }

    public static String buildCard(String title, int count, WatchLog event) {
        JSONObject area = event.getIpInfo();
        String location = area == null ? "" : Stream.of("province", "city", "district")
                .map(area::getString).filter(StringUtils::isNotBlank).collect(Collectors.joining(" "));
        String body = "标题：" + clean(title) + "\n观看次数：" + count
                + "\n北京时间：" + BEIJING.format(event.getCreateTime().toInstant())
                + "\nIP：" + clean(event.getIp()) + "\n地区：" + clean(location)
                + "\n用户代理：" + clean(event.getUserAgent());
        return JSON.toJSONString(Map.of(
                "header", Map.of("template", "blue", "title", plain("视频观看记录")),
                "elements", List.of(Map.of("tag", "div", "text", plain(body)),
                        Map.of("tag", "hr"),
                        Map.of("tag", "note", "elements", List.of(plain("来源：oneclick.video"))))));
    }

    public void notifyWatch(String title, int count, WatchLog event) {
        if (StringUtils.isAnyBlank(appId, secret, chatId)) {
            return;
        }
        String card = buildCard(title, count, event);
        worker.execute(() -> {
            try {
                send(card);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            } catch (IOException | RuntimeException e) {
                log.warn("飞书观看通知发送失败");
            }
        });
    }

    void send(String card) throws IOException, InterruptedException {
        JSONObject auth = post("auth/v3/tenant_access_token/internal",
                Map.of("app_id", appId, "app_secret", secret), null);
        String token = auth.getString("tenant_access_token");
        if (StringUtils.isBlank(token) || card.contains(token) || card.contains(secret)) {
            throw new IOException("飞书鉴权或卡片校验失败");
        }
        post("im/v1/messages?receive_id_type=chat_id",
                Map.of("receive_id", chatId, "msg_type", "interactive", "content", card), token);
    }

    private JSONObject post(String path, Map<String, String> body, String token)
            throws IOException, InterruptedException {
        var request = HttpRequest.newBuilder(URI.create(API + path)).timeout(Duration.ofSeconds(2))
                .header("Content-Type", "application/json; charset=utf-8")
                .POST(HttpRequest.BodyPublishers.ofString(JSON.toJSONString(body)));
        if (token != null) {
            request.header("Authorization", "Bearer " + token);
        }
        var response = client.send(request.build(), HttpResponse.BodyHandlers.ofString());
        if (response.statusCode() != 200) {
            throw new IOException("飞书请求失败");
        }
        JSONObject result = JSON.parseObject(response.body());
        if (!Integer.valueOf(0).equals(result.getInteger("code"))) {
            throw new IOException("飞书接口返回错误");
        }
        return result;
    }
}
