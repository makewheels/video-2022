package com.github.makewheels.video2022.share;

import com.github.makewheels.video2022.video.VideoRepository;
import com.github.makewheels.video2022.video.bean.entity.Video;
import com.github.makewheels.video2022.video.bean.entity.Watch;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

class ShareRedirectTest {
    private final ShareLinkRepository links = mock(ShareLinkRepository.class);
    private final VideoRepository videos = mock(VideoRepository.class);
    private MockMvc mvc;

    @BeforeEach
    void setup() {
        ShareLinkService service = new ShareLinkService();
        ReflectionTestUtils.setField(service, "shareLinkRepository", links);
        ReflectionTestUtils.setField(service, "videoRepository", videos);
        ShareController controller = new ShareController();
        ReflectionTestUtils.setField(controller, "shareLinkService", service);
        mvc = MockMvcBuilders.standaloneSetup(controller).build();
        ShareLink link = new ShareLink();
        link.setVideoId("v_internal");
        when(links.getByShortCode("abcd1234")).thenReturn(link);
    }

    @ParameterizedTest
    @ValueSource(strings = {"/s/abcd1234", "/share/s/abcd1234"})
    void redirectsToWatchId(String path) throws Exception {
        Video video = new Video();
        Watch watch = new Watch();
        watch.setWatchId("abc123");
        video.setWatch(watch);
        when(videos.getById("v_internal")).thenReturn(video);
        mvc.perform(get(path).header("Referer", "https://example.org/"))
                .andExpect(status().isFound()).andExpect(redirectedUrl("/watch/abc123"));
        verify(links).incrementClickCount("abcd1234", "https://example.org/");
    }

    @Test
    void missingTargetsDoNotCountAsClicks() throws Exception {
        mvc.perform(get("/s/missing")).andExpect(status().isNotFound());
        mvc.perform(get("/s/abcd1234")).andExpect(status().isNotFound());
        when(videos.getById("v_internal")).thenReturn(new Video());
        mvc.perform(get("/s/abcd1234")).andExpect(status().isNotFound());
        verify(links, never()).incrementClickCount(any(), any());
    }
}
