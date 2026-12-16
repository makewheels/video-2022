package com.github.makewheels.video2022.watch.play;

import com.github.makewheels.video2022.system.context.Context;
import com.github.makewheels.video2022.utils.IpService;
import com.github.makewheels.video2022.video.VideoRepository;
import com.github.makewheels.video2022.video.bean.entity.Video;
import com.github.makewheels.video2022.video.constants.VideoStatus;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.data.mongodb.core.MongoTemplate;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

@ExtendWith(MockitoExtension.class)
class WatchNotificationTest {
    @Mock private WatchRepository logs;
    @Mock private VideoRepository videos;
    @Mock private MongoTemplate mongo;
    @Mock private IpService ips;
    @Mock private FeishuWatchNotifier notifier;
    @InjectMocks private WatchService service;
    private final Context context = new Context();

    @BeforeEach
    void setup() {
        context.setVideoId("video");
        context.setSessionId("session");
        RequestContextHolder.setRequestAttributes(new ServletRequestAttributes(new MockHttpServletRequest()));
        Video video = new Video();
        video.setId("video");
        video.setStatus(VideoStatus.READY);
        video.setTitle("标题");
        when(videos.getById("video")).thenReturn(video);
        when(videos.addWatchCount("video")).thenReturn(7);
    }

    @AfterEach
    void resetRequest() {
        RequestContextHolder.resetRequestAttributes();
    }

    @Test
    void onlyAfterSaveAndOnceEvenIfQueueFails() {
        when(logs.isWatchLogExist("video", "session", VideoStatus.READY)).thenReturn(false, true);
        WatchLog saved = new WatchLog();
        when(mongo.save(any(WatchLog.class))).thenReturn(saved);
        doThrow(new IllegalStateException()).when(notifier).notifyWatch("标题", 7, saved);
        assertEquals(0, service.addWatchLog(context, VideoStatus.READY).getCode());
        assertEquals(0, service.addWatchLog(context, VideoStatus.READY).getCode());
        var order = inOrder(mongo, notifier);
        order.verify(mongo).save(any(WatchLog.class));
        order.verify(notifier).notifyWatch("标题", 7, saved);
        verifyNoMoreInteractions(notifier, mongo);
        verify(ips, times(2)).getIpInfo(anyString());
    }

    @Test
    void failedSaveDoesNotNotify() {
        when(mongo.save(any(WatchLog.class))).thenThrow(new IllegalStateException());
        assertThrows(IllegalStateException.class, () -> service.addWatchLog(context, VideoStatus.READY));
        verifyNoInteractions(notifier);
    }
}
