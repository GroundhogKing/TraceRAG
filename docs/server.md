# 独立 Server 部署

[返回首页](../README.md) · [四个 MCP 工具及参数](guide.md#可用工具) · [知识库和文档资源](guide.md#可用资源)

独立 Server 使用 Streamable HTTP，支持 Linux x86-64 和 Windows。它不启动 Qt，不读取桌面端的聊天密钥，也不需要生成模型 API Key。所有客户端共享一个 Bearer 令牌和同一组工具，可访问该实例下的所有知识库。仅向可信客户端提供凭证。

## Docker Compose 快速启动

在安装有 Docker Engine 和 Compose 插件的 Linux 服务器上，从项目根目录运行以下命令。使用项目自带的 README 建立演示库。第一次下载模型需要能访问 Hugging Face，重复启动无需重新下载。

Docker 构建默认从阿里云 HTTPS 镜像下载 Debian 软件包、安全更新和 Python 依赖，不改变宿主机的软件源。基础镜像和模型下载地址保持不变。如果需要切回上游，可将下方构建命令替换为 `docker compose build --build-arg DEBIAN_MIRROR=https://deb.debian.org --build-arg PYPI_MIRROR=https://pypi.org/simple/ server`。

~~~bash
mkdir -p imports
cp -n .env.server.example .env.server
docker compose build server
docker compose run --rm server init-token
docker compose run --rm server models
docker compose run --rm server create-base demo
docker compose run --rm server import --base demo /app/README.md
docker compose run --rm server list-documents --base demo
docker compose up -d
docker compose ps
docker compose logs --tail 30 server
curl -fsS http://127.0.0.1:8765/healthz
~~~

等到日志显示服务启动完成后再检查健康状态。首次初始化、模型加载或索引升级可能需要一些时间。重启已有实例只需 `docker compose up -d`。遇到端口占用时，检查主机上是否已有桌面端或其他服务在使用 8765。

- 默认只发布到宿主机 `127.0.0.1:8765`。容器内监听所有 IPv4 接口，宿主机端口映射由 [compose.yaml](../compose.yaml) 控制。
- 两个命名卷分别持久化数据与模型。请保留卷，避免使用 `docker compose down -v`。同一实例使用固定的 Compose 项目名。
- 镜像以内置的非 root 用户运行，UID 为 10001。宿主机 `imports/` 映射到只读的 `/imports`，确保该用户可读取要导入的文件。只将待导入文档放在这个目录中。
- 已有模型时，可在停服状态把含 `bge-m3/` 和 `bge-reranker-base/` 的模型目录复制到卷，跳过上面的 `models` 命令。每个模型目录需包含 `tokenizer.json` 和 `model_quantized.onnx`。

~~~bash
docker compose run --rm -v "$PWD/data/models:/source:ro" --entrypoint cp server -R /source/bge-m3 /source/bge-reranker-base /opt/tracerag-models/
~~~

## 直接使用 Python

在 Linux 上准备 Python 3.13、venv 和系统运行库。Debian 系列的系统依赖可参考 [Dockerfile](../Dockerfile)。在项目根目录运行以下命令。

~~~bash
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-server.txt
cp -n .env.server.example .env.server
python -m rag_studio.server init-token
python -m rag_studio.server models
python -m rag_studio.server create-base demo
python -m rag_studio.server import --base demo README.md
python -m rag_studio.server
~~~

Windows 可在现有项目虚拟环境中运行相同的 Python 命令，先用 `.\.venv\Scripts\Activate.ps1` 激活，配置文件可从 [示例](../.env.server.example) 复制。独立模式使用自己的令牌文件，桌面端仍使用 Windows DPAPI。

默认前台运行，Ctrl+C 停止。可使用 `python -m rag_studio.server --host 127.0.0.1 --port 8766` 临时修改监听参数。需要守护运行时，可使用上面的 Compose 方案。请勿开启多 worker 或对同一目录启动多个实例。

## 连接客户端

1. 本机地址为 `http://127.0.0.1:8765/mcp`。从其他设备访问时先配置下方的 HTTPS 反向代理。
2. 在私密终端读取令牌。直接运行时默认文件为 `data/server/mcp.key`，Docker 使用 `docker compose exec server cat /var/lib/tracerag/mcp.key`。此命令会在终端显示密钥，避免录屏或输出到共享日志。
3. 选择 Streamable HTTP，将令牌填入客户端的 Bearer 凭证栏。使用自定义请求头时，格式为 `Authorization: Bearer <令牌>`。请勿把令牌放进 URL、源代码或聊天中。
4. 请求客户端列出知识库，在 demo 中搜索「混合检索是如何工作的？」并获取第一个命中片段的上下文。用 `docker compose run --rm server calls --limit 5` 查看工具调用记录。

`GET /healthz` 无需凭证，只返回 `ok`，表示服务已完成启动。它不会实时检查每次检索的结果。访问 `/mcp` 缺少令牌或令牌错误返回 401。Host 不在允许列表时返回 421，Origin 不符时返回 403。普通浏览器直接打开 MCP 地址无法完成 MCP 握手。

<a id="rest-api"></a>

## 只读 REST API

桌面端请使用[本机 REST API 设置](guide.md#只读-rest-api)。独立 Server 默认关闭 REST。更新代码后，原生环境先安装最新的 `requirements-server.txt`，Docker 用户需重新构建镜像。编辑 `.env.server`，按需设置以下三项。

~~~dotenv
TRACERAG_REST_ENABLED=true
TRACERAG_REST_ENDPOINTS=list_knowledge_bases,list_documents,search,get_chunk,knowledge_bases,documents
TRACERAG_REST_DOCS=false
~~~

已有 Docker 实例执行 `docker compose up -d --build --force-recreate server`。原生运行时重启 Server。无需重新导入文档或生成令牌。

- REST 和 MCP 共用同一枚 Bearer 令牌、同一个工作区及索引，开放项分别配置。**开启 REST 且省略 ENDPOINTS 时开放全部六项，包括所有库内文档的解析全文**。仅需检索可只填写 `list_knowledge_bases,search`。禁用的接口不注册，不能通过 API 修改配置。将 MCP 两组开放项同时设为空可只运行 REST。
- `TRACERAG_REST_DOCS=true` 时，允许无需令牌访问本机 [Swagger UI](http://127.0.0.1:8765/docs) 和 [OpenAPI JSON](http://127.0.0.1:8765/openapi.json)。页面使用本地静态资源，只展示启用的接口。点击 Authorize 输入令牌本身即可调试，业务请求始终需要鉴权。默认不向公网转发文档。

| 方法及路径 | 开放项 | 返回内容 |
| --- | --- | --- |
| GET `/api/v1/bases` | `list_knowledge_bases` | `knowledge_bases`，含 ID、名称和文档数 |
| GET `/api/v1/bases/{base_id}/documents` | `list_documents` | `documents`，含文档 ID、名称和片段数 |
| POST `/api/v1/search` | `search` | `results`，含排名、文档信息、片段编号、位置和原文 |
| GET `/api/v1/bases/{base_id}/documents/{doc_id}/chunks/{chunk_id}?context=1` | `get_chunk` | `chunk`、`before`、`after`，片段从 1 编号，前后各 0–5 个 |
| GET `/api/v1/bases/{base_id}` | `knowledge_bases` | 知识库详情及文档清单，开放全文时包含相对路径 `content_url` |
| GET `/api/v1/documents/{doc_id}/content` | `documents` | `document_id`、`name` 和解析全文 `content`，仅限至少属于一个知识库的文档 |

以下示例在服务器本机执行，先安全设置环境变量 `TRACERAG_TOKEN`，将第二条命令中的 ID 替换为第一条返回的 `knowledge_base_id`。检索参数和默认值与 [MCP search](guide.md#可用工具) 一致。

~~~bash
url=http://127.0.0.1:8765/api/v1
curl -fsS -H "Authorization: Bearer $TRACERAG_TOKEN" "$url/bases"
curl -fsS -H "Authorization: Bearer $TRACERAG_TOKEN" -H "Content-Type: application/json" \
  -d '{"knowledge_base_id":"kb:替换为实际ID","query":"如何启动 TraceRAG？","top_k":5,"method":"hybrid","rerank":true}' "$url/search"
~~~

令牌无效返回 401，Origin 或 Host 被拒绝返回 403 或 421，资源缺失或接口未开放返回 404，参数不合法返回 422，索引繁忙返回 503。使用 `calls` 查看已进入业务处理的调用，`protocol` 区分 `REST` 和 `MCP`，历史记录标为 `MCP`。不记录查询内容、正文或令牌。

### 远程访问

现有反向代理默认仅转发 `/mcp`。启用远程 REST 时，保留鉴权、请求头校验及原始路径，禁止直接暴露 8765。使用本仓库的 Caddy 脚本时，在 HTTPS 站点内、`route {` 之前定义 `@tracerag path /mcp /api/v1/*`。再把原有的 `handle /mcp {` 改为 `handle @tracerag {`，保留原处理块内容和末尾的 404。不要使用会移除路径前缀的 `handle_path`。

使用 Nginx 示例时，复制 `location = /mcp` 块并将新块首行替换为 `location ^~ /api/v1/ {`。验证配置后重新加载对应代理，确认公网无令牌访问 `/api/v1/bases` 返回 401。保留原有博客及其他路由。

## 知识库维护

本地管理命令不会通过 HTTP 提供。为避免多个进程同时操作本地 Chroma 索引，除 `calls` 外，执行下列命令前先停服。文件锁冲突会返回非零退出码。更新文档后无需重建镜像。

~~~bash
docker compose stop server
docker compose run --rm server list-bases
docker compose run --rm server import --base demo /imports
docker compose run --rm server list-documents --base demo
docker compose up -d
~~~

直接运行时将 `docker compose run --rm server` 替换为 `python -m rag_studio.server`，并使用主机上的文件路径。可用 `--help` 查看命令。

| 命令 | 说明 |
| --- | --- |
| `create-base NAME` | 新建知识库，输出 ID |
| `list-bases` | 列出知识库名称、ID 和成员数 |
| `import --base NAME PATH ...` | 递归导入文件或目录，按内容去重。部分失败时保留成功项，列出错误并以非零状态退出 |
| `list-documents --base NAME` | 列出库内文档和片段数 |
| `remove-member --base NAME DOCUMENT_ID` | 移出指定知识库，保留共享索引和其他库的成员关系 |
| `calls --limit 20` | 读取本地记录，可在线执行。保留最近 500 次，时间为 UTC，不记录检索词或原文 |
| `init-token` | 生成固定随机令牌文件，已有文件时拒绝覆盖 |
| `init-token --rotate` | 停服后生成新令牌，重新启动服务并更新客户端凭证 |
| `models` | 下载和校验向量模型与重排序模型 |

`--base` 接受知识库名称或 ID。导入目录是一次性操作，源文件变化不会自动同步。文件内容修改后再导入会生成新文档。如需替换旧版本，应核对新文档后移出旧成员。备份时先停服，备份整个数据目录及原始资料，并妥善保护密钥。

## 配置

原生运行优先使用命令行监听参数，其次为进程环境变量和项目根目录的 `.env.server`。相对路径从当前工作目录解析。Compose 使用 `.env.server` 注入配置，监听地址、端口和卷路径由 Compose 的 environment 段覆盖。修改配置后用 `docker compose up -d --force-recreate` 重建容器。

| 环境变量 | 默认值或用途 |
| --- | --- |
| `TRACERAG_HOST`、`TRACERAG_PORT` | 原生默认 `127.0.0.1`、`8765`，容器内 `0.0.0.0`、`8765` |
| `TRACERAG_PUBLIC_URL` | 可选的 HTTPS 来源，例如 `https://rag.example.com`，不加路径 |
| `TRACERAG_TOOLS` | 逗号分隔的工具名，未设置时开放四项。设为空字符串可关闭全部工具 |
| `TRACERAG_RESOURCES` | `knowledge_bases` 开放知识库目录与文档清单，`documents` 开放所有库内文档全文。新模板包含两项，旧配置缺失此变量或值为空时关闭资源 |
| `TRACERAG_REST_ENABLED` | 默认 `false`。设为 `true` 开放只读 REST 接口 |
| `TRACERAG_REST_ENDPOINTS` | 逗号分隔的[接口开放项](#rest-api)。省略时默认六项，启用 REST 时不能为空 |
| `TRACERAG_REST_DOCS` | 默认 `false`。需同时启用 REST 才会提供 Swagger UI 和 OpenAPI JSON |
| `TRACERAG_DATA_DIR` | 原生默认 `data/server`，容器内 `/var/lib/tracerag`。其下 `chroma/` 保存索引、知识库和调用记录 |
| `TRACERAG_MODEL_DIR` | 原生默认 `data/models`，容器内 `/opt/tracerag-models` |
| `TRACERAG_MCP_TOKEN_FILE` | 默认数据目录下的 `mcp.key`。Linux 新建文件仅当前用户可读写，明文存储，需限制目录和备份权限 |
| `TRACERAG_MCP_TOKEN` | 可由部署环境注入的替代凭证，不与自定义密钥文件同时配置。建议使用至少 32 字节安全随机数生成的 URL 安全令牌 |
| `TRACERAG_LOG_LEVEL` | Uvicorn 日志级别，默认 `info`，支持 `warning`、`error` |

启用 `search` 时启动会加载两个模型。仅测试无模型部署时，可以只启用 `list_knowledge_bases`，跳过模型下载和文档导入。导入文档仍需要向量模型。桌面端的历史会话、令牌和资料不会自动迁移。

### 仅开放知识库和文档资源

在 `.env.server` 中保持 REST 关闭，设置以下两行即可只提供 MCP Resources，无需开启工具或加载检索模型。工具和资源共用 Bearer 令牌。所有协议均未开放任何能力或配置包含未知项时启动会失败。

~~~dotenv
TRACERAG_TOOLS=
TRACERAG_RESOURCES=knowledge_bases,documents
~~~

修改后重启服务。更新 Docker 代码时运行 `docker compose up -d --build --force-recreate`。在支持资源的客户端浏览 `tracerag://knowledge-bases`，通过返回的 URI 读取库内文档。读取操作以 `resources/read` 记入调用记录，不记录正文。

## 阿里云 ECS 与 HTTPS

<a id="ip-https"></a>

### 无域名的固定公网 IPv4

#### 已有 Caddy 博客，443 空闲

如果已在独立目录使用 Docker Compose 运行 Caddy，请直接管理现有 Compose 服务，跳过安装脚本。以下命令适用于目录为 `~/tracerag-caddy`、服务名为 `https` 的部署。Caddy 自动管理续期，保留挂载到 `/data` 的卷和配置目录。不要执行 `docker compose down -v`。

```bash
cd ~/tracerag-caddy
docker compose ps
docker compose logs --tail 40 https
openssl s_client -connect 127.0.0.1:443 -noservername </dev/null 2>/dev/null | openssl x509 -noout -issuer -dates
# 仅在需要暂停或恢复 HTTPS 时使用以下命令
# docker compose stop https
# docker compose start https
```

**新安装**

在 Ubuntu 上使用 [Caddy 部署脚本](../deploy/tracerag-caddy.sh)。保留博客的 80 端口及配置，复用现有 Caddy 2.11+ 程序或单个官方 Caddy 容器的镜像，启动独立的 `tracerag-caddy.service`。仅放行公网 TCP 443，保留博客和 SSH 原有规则。使用 TLS-ALPN-01 验证和 Caddy 内置自动续期，无需 Certbot。要求 443 直达本机，前置 TLS 终止代理会干扰验证。

1. 在项目根目录运行 `scp ./deploy/tracerag-caddy.sh USER@PUBLIC_IP:~/`，再运行 `ssh USER@PUBLIC_IP`。替换登录用户和固定公网 IPv4。
2. 在服务器运行 `sudo bash ~/tracerag-caddy.sh PUBLIC_IP`。同意证书协议和公开记录后输入 `yes`。如果未找到兼容版本，可在命令末尾添加 `--docker`，单独拉取官方 Caddy 2.11 Alpine 镜像，保留博客版本。Docker 模式使用宿主机网络和独立证书卷。
3. 脚本校验配置、证书、鉴权、Origin 和 HTTP 首页内容。首页内容动态变化也会触发检查失败。首次验证失败时停止新服务。成功后从外部运行 `curl -i https://PUBLIC_IP/mcp`，未携带令牌应返回 401。此方案只代理 `/mcp`，不包含下方 Nginx 示例的限流功能。
4. 用 `sudo journalctl -u tracerag-caddy -n 40 --no-pager` 查看签发与续期日志。撤销 HTTPS 入口可运行 `sudo systemctl disable --now tracerag-caddy`，保留证书和博客。不要同时运行下面的 Nginx 脚本。

#### 没有其他站点，80 和 443 均空闲

[部署脚本](../deploy/tracerag-https.sh) 适用于使用 systemd 的 Ubuntu 24.04，建议在没有其他网站的主机上运行。先确认 TraceRAG 已在本机 `127.0.0.1:8765` 提供服务。脚本在宿主机安装 Nginx 和独立环境中的 Certbot，保留容器、数据卷和令牌。公网请求由 Nginx 校验 Host 和 Origin，仅将 HTTPS 的 `/mcp` 转给本机，使用本机 Host，移除已检查的 Origin。此方式无需设置 `TRACERAG_PUBLIC_URL`。

1. 在 ECS 安全组和已启用的主机防火墙放行入站 TCP 80（所有 IPv4，用于 HTTP-01 验证及续期）和 TCP 443（尽量限定客户端公网 IP）。保留 SSH，禁止公网访问 8765。80 仅提供验证文件，其他路径返回 404。
2. 在项目根目录执行 `scp ./deploy/tracerag-https.sh USER@PUBLIC_IP:~/` 和 `ssh USER@PUBLIC_IP`。将 USER 和 PUBLIC_IP 换成登录用户和固定公网 IPv4。
3. 在服务器执行 `sudo bash ~/tracerag-https.sh PUBLIC_IP`。阅读订户协议，接受协议和证书公开记录后输入 `yes`。脚本先进行模拟签发，再申请正式证书，最后模拟续期并测试重载。出现端口冲突时先执行 `sudo ss -ltnp`，确认现有站点用途。修复网络或端口问题后可用相同 IP 重跑。
4. 看到 PASS 后，从客户端运行 `curl -i https://PUBLIC_IP/mcp`（Windows 使用 `curl.exe`）。未带令牌应返回 401。用 MCP 客户端连接同一地址，携带服务器的 Bearer 令牌调用工具。不要跳过证书校验。

[Let's Encrypt IP 证书](https://letsencrypt.org/2026/03/11/shorter-certs-certbot) 有效期约 6 天。保留 80 端口开放。定时器每 6 小时检查一次，额外随机延迟最多 15 分钟。证书到期前由 Certbot 自动续期，成功后检查配置并重载 Nginx。脚本使用独立配置目录 `/etc/tracerag-https/letsencrypt`，未设置邮件提醒。定期检查定时器和日志，尤其在服务器停机或网络变更后。

```bash
systemctl list-timers --all tracerag-renew.timer
sudo journalctl -u tracerag-renew.service -n 30 --no-pager
sudo openssl x509 -in /etc/tracerag-https/letsencrypt/live/tracerag-ip/fullchain.pem -noout -dates
```

### 已有域名和证书

建议将 Nginx 部署在同一宿主机。准备域名和对应证书，将域名解析到 ECS。保留现有管理通道，为 MCP 在安全组和主机防火墙中只放行需要的 HTTPS 443 入口，尽量限制来源地址，避免开放 8765。

1. 在 `.env.server` 设置 `TRACERAG_PUBLIC_URL=https://rag.example.com`，替换为实际域名，重启服务。
2. 参考 [Nginx 配置](../deploy/nginx.conf.example)，替换域名及证书路径，放到 Nginx 的 http 配置上下文中。该示例仅转发 `/mcp`，保留 Host 和 Authorization，并限制请求速率。
3. 在服务器运行 `sudo nginx -t`，通过后执行 `sudo systemctl reload nginx`。
4. 从客户端运行 `curl -i https://rag.example.com/mcp`，未带凭证时应返回 401。再使用 MCP 客户端携带令牌完成握手和工具调用。

请为云端创建新令牌，不要复用已在聊天中分享过的桌面令牌。当前服务只提供共享凭证，没有按客户端或知识库划分权限。需要隔离数据时，应使用不同的数据目录和独立实例。
