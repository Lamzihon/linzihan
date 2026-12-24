# 快递取件系统的 Kubernetes 部署与负载均衡观测

项目以实验四的单节点 Ubuntu 虚拟机为基础。快递登记、按手机尾号查询、取件和管理页面继续使用镜像 `delivery-app:v1` 中的原 Flask 应用。新增入口、持久化、容器自愈、网络隔离、业务指标和多组负载实验。

## 课程设计验收入口

[进入创新配置与复测步骤](innovation/README.md)　·　[业务分流](innovation/04-ingress.yaml)　·　[CSI快照](innovation/tests/volume.sh)　·　[监控和告警](innovation/05-monitor.yaml)　·　[QPS扩容](innovation/hpa-qps.yaml)

原应用在default，新版在delivery-plus。原配置和实验数据不互相覆盖。验收时先在原节点执行下面的命令。读操作只验证运行情况，压测和故障操作需另外启动。

```bash
cd ~/k8s-advanced
bash scripts/verify.sh
bash innovation/verify.sh
```

原业务用delivery.example.com。灰度演示用plus.delivery.example.com。站点负载和通知记录可在plus.delivery.example.com/station或status.delivery.example.com查看。均使用本实验内网HTTP。浏览器入口及实拍记录存放在本机课程设计材料中。下文描述原业务的搭建与实验，创新组件的部署、开机恢复与使用方法见[独立说明](innovation/README.md)。

### 全删自愈、缩容502和十副本分流

[逐轮结果和复算方法](validation/README.md) · [匿名逐次记录](validation/trials.json) · [离线复核](tests/review_transitions.py)

| 项目 | 实测结果 |
| --- | --- |
| 按标签删除全部Flask副本 | 六轮均补建两个新实例，端点为空时仍会短暂中断 |
| 10缩至2，修复前后各三轮 | 触发后每轮前30次请求，502从35/90降至0/90 |
| HPA自动回收三轮 | 副本从十个回到两个，2,146次独立首页探测均成功 |
| 十副本分流 | 九批共240万次请求全部成功，共同窗口计数CV为0.0451%～0.1224% |

在仓库根目录执行以下命令，只核对本地记录。

~~~bash
python3 -B tests/review_transitions.py
~~~

### 八组配置各复测三轮

另做 **24 批、4,200,000 次请求**，100 并发，应用记录 **3,949,954 次 2xx**。原来 8 批的 140 万次保留为首测，分开列示。本次还按每条请求的原始耗时重算分位数。

| 固定双副本 | 三轮应用成功数 | 每秒成功响应中位数 | 三批 P95 中位数 |
| --- | ---: | ---: | ---: |
| Werkzeug | 282,987 / 300,000 | 1,151.05 | 161 ms |
| Waitress | 300,000 / 300,000 | 2,847.88 | 77 ms |

[三轮结果、逐批对照及复现方法](benchmarks/README.md)　·　[逐批 CSV](benchmarks/batches.csv)　·　[脱敏 JSON](benchmarks/repeated.json)　·　[离线复算脚本](tests/repeats.py)

在项目根目录执行 `python3 -B tests/repeats.py --published benchmarks/repeated.json`，可从公开的批次值重算分组摘要，无需访问主机。原始耗时、监控和受限记录在本地完整资料中。

### 首测与扩展应用的实测结果

- 基础快递系统按 20% CPU 目标完成 400000 次请求，100 并发，失败 0，应用计数为 400000 次 2xx，P95 为 53 毫秒。首次观察到 6 个和 10 个就绪副本的时间分别为 47.37 和 61.86 秒。停压后自动回到 2 个副本。历史 50% 组首次观测到 10 个副本为 76.21 秒。这两批为首测，未控制指标刷新相位，不能据此断定单独降低阈值就会带来固定收益。

- 按0%、10%、30%、50%、100%、0%切换金丝雀权重。每档1000次请求，v2命中数为0、101、304、498、1000、0。回退档没有新版本响应。
- 每种伸缩策略各跑3轮。每轮90批，每秒72次，单批并发4。CPU组的稳定版峰值均为2个就绪副本，QPS组按轮次为5、5、6个。两组共享同一入口和相同资源配置。副本数随采样时间波动，结果仅描述本次单节点负载。
- 使用每轮独立的通知起点核对告警与恢复。Longhorn快照的恢复实例保持隔离，原卷保留之后的写入。原始采样、实机截图与论文只存放在本地交付包。

## 先看服务

只在原 VMware NAT 教学网络内运行。保留了课程要求的 HTTP 服务和指定版本的 Ingress 控制器。该控制器已结束维护，参见 [Kubernetes 公告](https://kubernetes.io/blog/2025/11/11/ingress-nginx-retirement/)。监控端口仅限实验网络，Grafana 提供匿名 Viewer。请勿将这些端口映射到公网。

| 目标 | 地址或命令 |
| --- | --- |
| 业务首页 | http://delivery.example.com/ |
| 查询与取件 | 从首页输入测试件的四位尾号 |
| 登记与汇总 | http://delivery.example.com/register 和 http://delivery.example.com/dashboard |
| Grafana | http://192.168.80.134:30300/d/delivery-lab/delivery?orgId=1 |
| Prometheus 目标 | http://192.168.80.134:30900/targets |
| 日常只读检查 | `bash scripts/verify.sh` |
| Ubuntu 重启后恢复 | `cd ~/k8s-advanced && bash scripts/resume.sh` |

浏览器需要把 `delivery.example.com` 解析到 `192.168.80.134`。课堂演示使用项目专用的 Chrome 会话，Windows 系统 hosts 保持原样。Ubuntu 节点本地也需要同一域名映射。直接输入节点 IP 缺少匹配的 Host，会收到默认路由的 404。实验四的 30500 和 30600 已改为集群内 Service。验证 HTTP 请求时也可临时指定本次解析。

```bash
curl --noproxy '*' --resolve delivery.example.com:80:192.168.80.134 -i http://delivery.example.com/health
```

## 部署依赖

- Ubuntu 24.04，主机名 `openstack-vm`，节点地址 `192.168.80.134`。实验四的 Kubernetes 1.30.14、containerd、Calico、Metrics Server 均已安装。应用命名空间为 default，监控命名空间为 monitoring。
- 实验四的 Docker 与 containerd 中已有本地 `delivery-app:v1` 及 `redis:7-alpine`。基础镜像需含 `/app/app.py`、Flask 与 Redis 依赖，应用导出 `app` 并实现 `/health`。实验四的 `flask-secret` 在节点上按需引用，项目不携带任何密钥。
- 主机工具包括 kubectl、bash、Python 3、Docker、ctr、curl、jq、openssl、ApacheBench。部署命令由配置好 kubectl 的普通用户执行。仅在镜像、服务和目录操作需要时使用 sudo。
- 目录中的 `vendor/NOTICE.md` 与许可证说明了上游模板及改动。该分支只包含本项目。浏览器个人资料、镜像、历史数据、测试记录和论文均保留在本地。

## 复现升级

已部署的虚拟机优先运行只读检查。下列步骤用于在同类实验四环境中复现。首先保存原配置、etcd 冷备和 Redis 快照，确认旧数据可读，暂停业务写入。若当前 Redis 有新数据，须先核对快照一致性，保留完整副本。不要在已有数据目录上重新播种。

### 1. 节点与镜像

该机复用 OpenStack，DevStack 的 etcd 和 Apache 会与本项目占用同一端口。切换到本实验会暂停相关服务。仅在确认原实验业务已停止后执行。下列命令不改开机策略。

```bash
cd ~/k8s-advanced
if swapon --noheadings --show=NAME | grep -qx /swap.img; then sudo swapoff /swap.img; fi
sudo systemctl stop devstack@etcd apache2
sudo systemctl start containerd kubelet
kubectl get nodes
kubectl apply --dry-run=server -f metrics-server.yaml
# 仅在同构的实验四节点缺少该组件时，确认权限和镜像后执行下一行
# kubectl apply -f metrics-server.yaml
kubectl wait --for=condition=Available apiservice/v1beta1.metrics.k8s.io --timeout=90s
kubectl top pods
getent hosts delivery.example.com
bash scripts/images.sh
sudo bash scripts/build-server.sh
```

若 Ubuntu 的 getent 未返回本机地址，在备份该虚拟机的 `/etc/hosts` 后检查并配置 `192.168.80.134 delivery.example.com`。Windows 端与 Ubuntu 的解析独立。镜像脚本为 Waitress 3.0.2 校验 PyPI wheel 的 SHA-256 并离线构建派生镜像，保留原标签。镜像导入 kubelet 读取的 k8s.io 命名空间。

[metrics-server.yaml](metrics-server.yaml) 就是实验四使用的 v0.7.2 清单。本机已有该服务，服务端试运行显示六个对象均未变更。它向 HPA 提供 CPU 用量。Prometheus 和 Grafana 用于保留、显示观测结果。这套教学清单沿用了实验网络的证书校验例外，只用于隔离的课程虚拟机。

### 2. 存储与应用

```bash
sudo install -d -o 999 -g 1000 -m 700 /srv/k8s-advanced/redis
kubectl apply -f redis-pv.yaml
kubectl wait --for=jsonpath='{.status.phase}'=Bound pvc/redis-pvc --timeout=60s
# 仅在目标目录为空且已核对原 RDB 时使用这一步
# sudo bash scripts/seed-rdb.sh /path/to/verified-snapshot.rdb
kubectl apply -f redis-deploy.yaml
kubectl rollout status deploy/redis
kubectl exec deploy/redis -- redis-cli PING
bash scripts/apply-observer.sh
kubectl apply -f redis-policy.yaml
```

`redis-pv.yaml` 将 1 GiB 的静态声明绑定到本机目录，回收策略为 Retain。hostPath 的容量声明不提供磁盘配额或跨节点容灾。Redis 保留一个写入者，启用 AOF 每秒刷盘与 RDB 快照。网络策略限制普通 Pod 到 Redis 的访问，仅允许同一命名空间下带 `app=flask-app` 的 Pod 访问 TCP 6379。该规则依赖支持 NetworkPolicy 的网络插件。

`app/observe.py` 从原镜像加载应用，以 Waitress 处理 HTTP 请求。存活检查使用 `/live`，就绪检查使用 `/health`。9101 只在集群内提供 `/metrics`。计数器只保留有限的实验阶段和响应类别。修改观察模块后重新创建 ConfigMap，并在需要时执行 `kubectl rollout restart deploy/flask-app` 使进程加载新代码。

### 3. 域名和查询重试

```bash
kubectl apply -f ingress-nginx.yaml
kubectl -n ingress-nginx rollout status deploy/ingress-nginx-controller
kubectl -n ingress-nginx wait --for=condition=complete job/ingress-nginx-admission-create job/ingress-nginx-admission-patch --timeout=120s
kubectl apply -f ingress.yaml -f query-retry.yaml
kubectl get ingress
curl --noproxy '*' -fsS http://delivery.example.com/health && kubectl apply -f services.yaml
```

控制器通过 hostNetwork 接入 80 端口。等健康检查成功后再移除业务 NodePort。主规则保留路径，禁止自动重放登记和取件操作。只有精确 `/query` 允许遇到指定上游错误或超时时再试一次。取件操作会修改数据，即使经浏览器访问也不加入重试。

### 4. 负载观测

```bash
bash scripts/prepare-monitoring.sh
bash scripts/verify.sh
```

Prometheus 每 5 秒抓取节点、kubelet cAdvisor 和 Flask 业务指标。只挂载 kubelet 的公开证书。存储最长保留 14 天并设 2 GB 上限，历史画面应及时另存。Grafana 的数据源使用集群 DNS `http://prometheus.monitoring.svc:9090`。首次运行生成随机管理员口令并直接写入 Secret。查看看板无需输入口令。看板 JSON 位于 `dashboards/delivery.json`。若只更新 JSON，重新执行 `bash scripts/apply-grafana.sh` 并等待挂载刷新。若修改了挂载的配置文件，检查后重新启动对应 Deployment。

CPU 的 1000 m 表示一个逻辑核。内存按活跃容器 ID 匹配，避免把重启前的旧序列重复累加。网络来自 Pod 的 eth0，不能按容器名过滤。图例显示 Pod 名末五位。在线数表示抓取成功的目标数，业务就绪以 Kubernetes 的状态为准。图上速率采用一分钟滑动窗口。

## 验收与复测

### 持久化

先在页面登记专用测试件，记下取件码和货架。以下操作会短暂中断单个 Redis 实例，须在本地课堂维护窗口内执行。重建前确认已经挂载 redis-pvc，并检查 AOF 已成功写入。

```bash
kubectl get pvc redis-pvc
kubectl exec deploy/redis -- redis-cli INFO persistence | grep '^aof_'
kubectl exec deploy/redis -- redis-cli SET course:check kept EX 3600 NX
kubectl exec deploy/redis -- redis-cli WAITAOF 1 0 4000
# 核对本地同步数量为 1 后，只删除上面查看的那个 Redis Pod
old=$(kubectl get pod -l app=redis -o name)
kubectl delete "$old" --timeout=90s
kubectl wait --for=condition=Ready pod -l app=redis --timeout=100s
kubectl exec deploy/redis -- redis-cli GET course:check
```

用原尾号查询测试件，核对编号、货架和状态，最后仅确认这件测试件的取件。临时校验键会过期。课程数据由真实包裹记录验证。

### 进程挂起与删除

在两个副本都已就绪时使用刚才登记且已取件的测试数据。脚本会暂停一个观察进程并记录容器重启，或只删除一个副本。测试脚本按 Pod UID 区分原地重启和重新创建。输出目录应放在仓库外。

```bash
read -r -p "测试件四位尾号 " tail4
read -r -p "测试件取件码 " sample
dest=$(mktemp -d "$HOME/course-run.XXXXXX")
python3 -B tests/recovery.py stall "$tail4" "$sample" --out "$dest/stall"
python3 -B tests/recovery.py delete "$tail4" "$sample" --out "$dest/delete"
```

在实验副本中可先仅启用主 Ingress 采集对照数据，再应用 `query-retry.yaml` 复测。每 0.5 秒尝试一次查询，单次读取超时为 1.6 秒。脚本核对 HTTP 状态、取件码和已取件提示。

### 负载与数据导出

默认命名空间采用 [hpa.yaml](hpa.yaml)。每个 Flask 副本请求 100m CPU，目标是该请求量的 20%，伸缩范围 2 至 10，缩容稳定窗口 60 秒。每组并发 100，默认发出 100000 次请求，持续组最多 400000 次。脚本限定本节点的首页，固定组临时锁定副本上下限，退出时恢复原范围。各组依次执行。

实验四原策略保存在 [tests/hpa-50.yaml](tests/hpa-50.yaml)。如需复现原 50% 对照，在独立复测时段先运行 `kubectl apply -f tests/hpa-50.yaml`，确认状态再发压。结束后用 `kubectl apply -f hpa.yaml` 恢复 20%，待指标有效后执行 `bash scripts/verify.sh`。两份配置控制同一个对象，选定其一即可。两组基础试验均与 delivery-plus 中的 CPU 和 QPS 对照分开。

```bash
dest=$(mktemp -d "$HOME/course-load.XXXXXX")
for stage in single double elastic; do
  python3 -Bu tests/load.py "$stage" --out "$dest/$stage" || break
done
python3 -Bu tests/load.py elastic --sustained --out "$dest/sustained"
python3 -B tests/export_metrics.py "$dest"/{single,double,elastic,sustained}
python3 -B tests/resource.py "$dest"/{single,double,elastic,sustained}
kubectl get hpa,pods
```

- `ab.txt` 给出完成量、非 2xx、长度异常、吞吐和分位时延。长度异常与非 2xx 可能重合，不能直接相加。每次请求的耗时保存在 `times.tsv.gz`。
- `result.json` 给出同批业务计数器前后差。核对 2xx 加非 2xx 与请求总数，若副本中途重启或消失，另查监控数据。扩容后应比较各副本共同在线时段。
- `pods.csv` 记录约每 5 秒的副本、HPA 和就绪状态。`metrics.csv` 和 `means.csv` 用 20 秒窗口辅助浏览。cAdvisor 原始更新不是严格每 5 秒一次，短窗口可能缺样。优先使用 `cadvisor.csv` 和 `resource.csv` 按原始时间戳计算的结果。空单元格表示样本不足。
- 如异常断电导致固定策略未恢复，先检查运行中的负载程序，再执行 `kubectl apply -f hpa.yaml` 并检查实际上下限。必要时执行 `kubectl patch hpa flask-app --type=merge -p '{"spec":{"minReplicas":2,"maxReplicas":10}}'`。
- 在专门的复现窗口中，可用 `kubectl patch deploy flask-app --type=strategic --patch-file tests/werkzeug.yaml` 切回实验四的内置服务对照。完成后用 `bash scripts/apply-observer.sh` 恢复 Waitress。业务以最终清单为准。

### 边界场景

| 场景 | 操作和判断 |
| --- | --- |
| 无效路径 | 请求 /no-such-path 返回 404，首页仍返回 200 |
| 卷未绑定 | 依次 apply tests/unbound-pvc.yaml 和 tests/pending-client.yaml，查看 Pending 和 FailedScheduling。先删测试 Pod，再删测试声明 |
| 探针过早 | apply tests/early-probe.yaml，约 30 秒后查看 RESTARTS 和事件，然后删除测试 Pod |
| 删除副本 | 使用 recovery.py 的 delete 模式，检查新 Pod 名和就绪时间 |
| 网络策略 | 在首次启用策略前后，用 tests/redis-client.yaml 中的临时客户端对 redis-service 执行一次带 3 秒时限的 PING，对比 Flask 的 /health。删除测试客户端，保留正式策略 |
