package com.github.makewheels.video2022.transcode;

import cn.hutool.core.util.IdUtil;
import com.alibaba.fastjson.JSONObject;
import com.github.makewheels.video2022.file.FileService;
import com.github.makewheels.video2022.system.environment.EnvironmentService;
import com.github.makewheels.video2022.transcode.bean.Transcode;
import com.github.makewheels.video2022.transcode.cloudfunction.CloudFunctionClient;
import com.github.makewheels.video2022.transcode.contants.Resolution;
import com.github.makewheels.video2022.transcode.contants.TranscodeProvider;
import com.github.makewheels.video2022.transcode.factory.TranscodeFactory;
import com.github.makewheels.video2022.transcode.factory.TranscodeService;
import com.github.makewheels.video2022.transcode.pipeline.ResolutionPlanner;
import com.github.makewheels.video2022.transcode.task.FcTask;
import com.github.makewheels.video2022.transcode.task.FcTaskRepository;
import com.github.makewheels.video2022.transcode.task.FcTaskStatus;
import com.github.makewheels.video2022.transcode.task.FcTaskSubmitter;
import com.github.makewheels.video2022.user.bean.User;
import com.github.makewheels.video2022.utils.IdService;
import com.github.makewheels.video2022.utils.OssPathUtil;
import com.github.makewheels.video2022.video.bean.entity.MediaInfo;
import com.github.makewheels.video2022.video.bean.entity.Video;
import com.github.makewheels.video2022.video.constants.VideoStatus;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.data.mongodb.core.MongoTemplate;
import org.springframework.data.mongodb.core.query.Criteria;
import org.springframework.data.mongodb.core.query.Query;
import org.springframework.data.mongodb.core.query.Update;
import org.springframework.stereotype.Service;
import org.springframework.util.Assert;

import jakarta.annotation.Resource;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;

/**
 * 发起转码。
 * <p>
 * CPU 函数 ffprobe 探测，探测回调后按显示短边
 * 选档，先持久化全部档位任务再逐档提交 CPU（remux）/ GPU（重编码）函数。
 */
@Service
@Slf4j
public class TranscodeLauncher {
    @Resource
    private EnvironmentService environmentService;

    @Value("${aliyun.oss.video.bucket}")
    private String bucket;
    @Value("${aliyun.oss.video.internal-endpoint}")
    private String internalEndpoint;

    @Value("${transcode.deadline.base-seconds:180}")
    private long deadlineBaseSeconds;
    @Value("${transcode.deadline.duration-multiplier:4}")
    private long deadlineDurationMultiplier;

    @Resource
    private MongoTemplate mongoTemplate;
    @Resource
    private FileService fileService;

    @Resource
    private TranscodeFactory transcodeFactory;
    @Resource
    private IdService idService;

    @Resource
    private ResolutionPlanner resolutionPlanner;
    @Resource
    private FcTaskSubmitter fcTaskSubmitter;
    @Resource
    private FcTaskRepository fcTaskRepository;
    @Resource
    private CloudFunctionClient cloudFunctionClient;

    // ==================== 入口 ====================

    /**
     * 开始转码（RawFileService 上传完成入口）
     */
    public void transcodeVideo(User user, Video video) {
        startProbe(video);
    }

    // ==================== 自建链路 ====================

    /**
     * 提交 PROBE 任务到自建 CPU 函数。探测回调后由 {@link #onProbeFinished} 继续选档提交。
     */
    public void startProbe(Video video) {
        if (!cloudFunctionClient.isConfigured(TranscodeProvider.ALIYUN_CLOUD_FUNCTION_CPU)) {
            throw new IllegalStateException("自建链路未配置（aliyun.cf.transcode.cpu.url / invoke-secret），"
                    + "已禁止进入新链路，videoId = " + video.getId());
        }
        String videoId = video.getId();
        String sourceKey = fileService.getKeyByFileId(video.getRawFileId());

        FcTask task = fcTaskSubmitter.createTask("PROBE", videoId, null);
        if (task.getPayloadSnapshot() != null) return;
        task.setProvider(TranscodeProvider.ALIYUN_CLOUD_FUNCTION_CPU);
        task.setAttemptId(IdUtil.nanoId(16));
        task.setAttemptCount(1);
        task.setDeadline(new Date(System.currentTimeMillis() + 300_000L));

        String outputDir = OssPathUtil.getVideoPrefix(video) + "/probe/" + task.getId();
        JSONObject payload = cloudFunctionClient.buildPayload(task, null, sourceKey, outputDir,
                environmentService.getCallbackUrl("/transcode/cloudFunctionCallback"));

        fcTaskSubmitter.submit(task, payload);
        log.info("已提交 PROBE 任务，videoId = {}, taskId = {}", videoId, task.getId());
    }

    /**
     * PROBE 回调处理：解析媒体信息、选档、先建全部档任务再逐档提交。
     * 由 FcTaskCallbackService 在任务身份校验通过后调用。
     */
    public void onProbeFinished(Video video, JSONObject manifest) {
        String videoId = video.getId();
        JSONObject media = manifest.getJSONObject("mediaInfo");
        Assert.notNull(media, "probe manifest 缺少 mediaInfo");

        applyProbeResult(video, media);
        mongoTemplate.updateFirst(org.springframework.data.mongodb.core.query.Query.query(
                org.springframework.data.mongodb.core.query.Criteria.where("id").is(videoId)),
                new org.springframework.data.mongodb.core.query.Update().set("mediaInfo", video.getMediaInfo()),
                Video.class);

        int displayShortSide = Math.min(media.getIntValue("displayWidth"),
                media.getIntValue("displayHeight"));
        List<String> resolutions = resolutionPlanner.planResolutions(displayShortSide);
        log.info("探测完成选档：videoId = {}, displaySize = {}x{}, shortSide = {}, 档位 = {}",
                videoId, media.getIntValue("displayWidth"), media.getIntValue("displayHeight"),
                displayShortSide, resolutions);

        long durationSec = video.getMediaInfo().getDuration() == null ? 60
                : video.getMediaInfo().getDuration() / 1000;
        long deadlineMs = clampDeadline(deadlineBaseSeconds + durationSec * deadlineDurationMultiplier);
        log.info("转码提交准备：videoId = {}, deadlineSec = {}", videoId, deadlineMs / 1000);

        // 第一步：先持久化全部档位任务，避免首档快回调误判全部完成
        List<Transcode> transcodes = new ArrayList<>();
        for (String resolution : resolutions) {
            transcodes.add(createTranscodeRecord(video, resolution));
        }

        // 全部函数任务与 payload 先持久化；任何一档提交前都已有全量恢复身份。
        List<FcTask> tasks = new ArrayList<>();
        for (Transcode transcode : transcodes) {
            String provider = resolutionPlanner.decideProvider(media, transcode.getResolution());
            transcode.setProvider(provider);
            mongoTemplate.save(transcode);
            TranscodeService transcodeService = transcodeFactory.getService(provider);
            tasks.add(transcodeService.prepare(video, transcode));
        }
        for (FcTask task : tasks) {
            if (FcTaskStatus.CREATED.equals(task.getStatus())) {
                fcTaskSubmitter.submit(task, task.getPayloadSnapshot());
            }
        }
    }

    private Transcode createTranscodeRecord(Video video, String targetResolution) {
        String id = "tr_fc_" + video.getId() + "_" + targetResolution;
        Transcode transcode = mongoTemplate.findById(id, Transcode.class);
        if (transcode != null) return transcode;
        transcode = new Transcode();
        transcode.setId(id);
        transcode.setUserId(video.getUploaderId());
        transcode.setVideoId(video.getId());
        transcode.setResolution(targetResolution);
        transcode.setSourceKey(fileService.getKeyByFileId(video.getRawFileId()));
        transcode.setM3u8Key(OssPathUtil.getM3u8Key(video, transcode));
        mongoTemplate.save(transcode);

        //反向追加，更新video的transcodeIds
        List<String> transcodeIds = video.getTranscodeIds();
        if (transcodeIds == null) transcodeIds = new ArrayList<>();
        transcodeIds.add(transcode.getId());
        video.setTranscodeIds(transcodeIds);
        mongoTemplate.updateFirst(org.springframework.data.mongodb.core.query.Query.query(
                org.springframework.data.mongodb.core.query.Criteria.where("id").is(video.getId())),
                new org.springframework.data.mongodb.core.query.Update().addToSet("transcodeIds", transcode.getId()),
                Video.class);
        return transcode;
    }

    /**
     * 探测结果写入 MediaInfo：基础字段 + 扩展字段。bitrate 统一 bps。
     */
    private void applyProbeResult(Video video, JSONObject media) {
        MediaInfo mediaInfo = video.getMediaInfo();
        if (mediaInfo == null) {
            mediaInfo = new MediaInfo();
            video.setMediaInfo(mediaInfo);
        }
        mediaInfo.setWidth(media.getIntValue("width"));
        mediaInfo.setHeight(media.getIntValue("height"));
        mediaInfo.setDisplayWidth(media.getInteger("displayWidth"));
        mediaInfo.setDisplayHeight(media.getInteger("displayHeight"));
        mediaInfo.setDuration(media.getLong("durationMs"));
        mediaInfo.setVideoCodec(media.getString("videoCodec"));
        mediaInfo.setAudioCodec(media.getString("audioCodec"));
        mediaInfo.setBitrate((int) media.getLongValue("bitrateBps"));
        mediaInfo.setFrameRate(media.getString("frameRate"));
        mediaInfo.setFrameRateMode(media.getString("frameRateMode"));
        mediaInfo.setSar(media.getString("sar"));
        mediaInfo.setRotation(media.getInteger("rotation"));
        mediaInfo.setPixFmt(media.getString("pixFmt"));
        mediaInfo.setBitDepth(media.getInteger("bitDepth"));
        mediaInfo.setColorPrimaries(media.getString("colorPrimaries"));
        mediaInfo.setColorTransfer(media.getString("colorTransfer"));
        mediaInfo.setColorSpace(media.getString("colorSpace"));
        mediaInfo.setColorRange(media.getString("colorRange"));
        mediaInfo.setDynamicRange(media.getString("dynamicRange"));
        mediaInfo.setAudioTrackCount(media.getInteger("audioTrackCount"));
        mediaInfo.setAudioTracks(media.getJSONObject("audioTracks"));
        mediaInfo.setResponse(new JSONObject());
        mediaInfo.getResponse().put("probe", media);
    }

    private long clampDeadline(long seconds) {
        return Math.min(Math.max(seconds, 300), 1740) * 1000;
    }
}
