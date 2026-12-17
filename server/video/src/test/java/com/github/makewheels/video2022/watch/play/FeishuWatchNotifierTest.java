package com.github.makewheels.video2022.watch.play;

import com.alibaba.fastjson.JSON;
import com.alibaba.fastjson.JSONObject;
import org.junit.jupiter.api.Test;

import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import org.mockito.ArgumentCaptor;
import java.util.Date;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class FeishuWatchNotifierTest {
    @Test
    void preview() {
        WatchLog event = new WatchLog();
        event.setCreateTime(new Date(0));
        event.setIp("192.0.2.1");
        event.setIpInfo(JSON.parseObject("{\"province\":\"浙江\",\"city\":\"杭州\",\"district\":\"西湖\"}"));
        event.setUserAgent("Browser/1.0\n<at id=all></at>");
        event.setSessionId("private-session");
        String json = FeishuWatchNotifier.buildCard("示例 **标题**", 12, event);
        JSONObject card = JSON.parseObject(json);
        assertEquals("blue", card.getJSONObject("header").getString("template"));
        var elements = card.getJSONArray("elements");
        assertEquals(3, elements.size());
        assertEquals("hr", elements.getJSONObject(1).getString("tag"));
        assertEquals("note", elements.getJSONObject(2).getString("tag"));
        assertEquals("plain_text", elements.getJSONObject(0).getJSONObject("text").getString("tag"));
        for (String field : new String[]{"示例", "12", "1970-01-01 08:00:00", "192.0.2.1", "浙江 杭州 西湖", "Browser/1.0"}) {
            assertTrue(json.contains(field), field);
        }
        assertFalse(json.contains("<at"));
        assertFalse(json.contains("private-session"));
        if (Boolean.getBoolean("watch.preview")) {
            System.out.println(json);
        }
    }

    @Test
    void excludesCredentialsAndMissingLocation() {
        WatchLog event = new WatchLog();
        event.setCreateTime(new Date());
        event.setUserAgent("Browser Authorization: Bearer hidden-value");
        String card = FeishuWatchNotifier.buildCard("play?access_token=hidden-value", 1, event);
        assertFalse(card.contains("hidden-value"));
        assertTrue(card.contains("地区：未知"));
    }

    @Test
    void disabledWithoutChat() {
        HttpClient client = mock(HttpClient.class);
        new FeishuWatchNotifier("app", "test-secret", "", client).notifyWatch("title", 1, null);
        verifyNoInteractions(client);
    }

    @Test
    @SuppressWarnings("unchecked")
    void exchangesTokenThenPostsOnceAndRejectsBusinessError() throws Exception {
        HttpClient client = mock(HttpClient.class);
        HttpResponse<String> response = mock(HttpResponse.class);
        when(response.statusCode()).thenReturn(200);
        when(response.body()).thenReturn("{\"code\":0,\"tenant_access_token\":\"test-token\"}", "{\"code\":1}");
        when(client.send(any(), any(HttpResponse.BodyHandler.class))).thenReturn(response);
        var notifier = new FeishuWatchNotifier("app", "test-secret", "chat", client);
        assertThrows(java.io.IOException.class, () -> notifier.send("{}"));
        var requests = ArgumentCaptor.forClass(HttpRequest.class);
        verify(client, times(2)).send(requests.capture(), any());
        var auth = requests.getAllValues().getFirst();
        assertEquals("https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal", auth.uri().toString());
        assertTrue(auth.headers().firstValue("Authorization").isEmpty());
        var message = requests.getValue();
        assertEquals("https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=chat_id", message.uri().toString());
        assertEquals("Bearer test-token", message.headers().firstValue("Authorization").orElseThrow());
        assertEquals(2, message.timeout().orElseThrow().toSeconds());
    }
}
