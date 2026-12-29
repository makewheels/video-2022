# ==========================================
# Video-2022 Docker 多阶段构建
# Stage 1: 构建前端 (web/)
# Stage 2: 构建后端 (archive/java/)
# Stage 3: 运行时 (JRE 21)
# ==========================================

# --- Stage 1: 构建前端 ---
FROM node:20-alpine AS frontend-builder
WORKDIR /build/web
RUN corepack enable
COPY web/package.json web/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY web/ ./
# 输出到 /build/static 供后端阶段复制 (覆盖 vite.config.ts 的 outDir)
RUN pnpm exec tsc -b && pnpm exec vite build --outDir /build/static --emptyOutDir

# --- Stage 2: 构建后端 ---
FROM maven:3.9-eclipse-temurin-21 AS backend-builder
WORKDIR /build

# 先复制 pom.xml 以利用 Docker 缓存
COPY archive/java/pom.xml ./archive/java/pom.xml
COPY archive/java/video/pom.xml ./archive/java/video/pom.xml
COPY archive/java/youtube/pom.xml ./archive/java/youtube/pom.xml

# 下载依赖 (可缓存)
RUN cd archive/java && mvn dependency:go-offline -pl video -am -Pspringboot --batch-mode --no-transfer-progress 2>/dev/null || true

# 复制源码
COPY archive/java/ ./archive/java/

# 复制前端构建产物到 static 资源目录
COPY --from=frontend-builder /build/static/ ./archive/java/video/src/main/resources/static/

# 构建 JAR
RUN cd archive/java && mvn package -DskipTests -pl video -am -Pspringboot --batch-mode --no-transfer-progress

# --- Stage 3: 运行时 ---
FROM eclipse-temurin:21-jre-alpine
WORKDIR /app

# 安装 curl 用于健康检查
RUN apk add --no-cache curl

COPY --from=backend-builder /build/archive/java/video/target/video-0.0.1-SNAPSHOT.jar app.jar

EXPOSE 5022

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD curl -sf http://localhost:5022/healthCheck || exit 1

ENTRYPOINT ["java", "-jar", "app.jar"]
