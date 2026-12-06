package com.github.makewheels.video2022.cover;

import com.alibaba.fastjson.JSON;
import com.github.makewheels.video2022.file.FileService;
import com.github.makewheels.video2022.system.response.ErrorCode;
import com.github.makewheels.video2022.system.response.Result;
import lombok.extern.slf4j.Slf4j;
import org.apache.commons.lang3.StringUtils;
import org.springframework.data.mongodb.core.MongoTemplate;
import org.springframework.stereotype.Service;

import java.util.Date;
import jakarta.annotation.Resource;

@Service
@Slf4j
public class CoverCallbackService {
    @Resource
    private MongoTemplate mongoTemplate;

    @Resource
    private FileService fileService;

    public Result<Void> youtubeUploadFinishCallback(String coverId) {
        Cover cover = mongoTemplate.findById(coverId, Cover.class);
        if (cover == null) {
            return Result.error(ErrorCode.COVER_NOT_EXIST);
        }
        String key = cover.getKey();
        //向对象存储确认文件存在
        String coverProvider = cover.getProvider();
        if (StringUtils.equalsAny(coverProvider, CoverProvider.ALIYUN_CLOUD_FUNCTION, CoverProvider.ALIYUN_MPS)) {
            if (!fileService.doesOSSObjectExist(key)) {
                return Result.error(ErrorCode.FILE_NOT_EXIST);
            }
        }
        //更新cover状态
        cover.setStatus(CoverStatus.READY);
        cover.setFinishTime(new Date());
        mongoTemplate.save(cover);
        log.info("成功处理搬运youtube封面回调，cover = {}", JSON.toJSONString(cover));
        return Result.ok();
    }
}
