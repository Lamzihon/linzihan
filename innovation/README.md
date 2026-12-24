# 快递站的灰度发布、存储恢复与业务伸缩

本目录对应课程设计的创新部分。在同一台实验四虚拟机中，`default` 保留原快递应用、原卷和原CPU压力试验，`delivery-plus` 使用独立的应用服务、Redis数据、业务指标和通知记录。验收时先核对环境，再按需启动实验。现场日常演示无需重新安装控制器、登记数据或重做压测。

## 现场查看

```bash
cd ~/k8s-advanced/innovation
bash verify.sh
bash tests/volume.sh check    # 做完快照试验后使用
python3 -B tests/review.py    # 完成三轮对照后使用
```

| 检查项 | 入口或文件 | 观察依据 |
|---|---|---|
| 域名与路径 | [04-ingress.yaml](04-ingress.yaml) · [tests/routes.py](tests/routes.py) | 主域名根路径到快递系统，/station和状态域名到独立服务 |
| 金丝雀发布 | [03-app.yaml](03-app.yaml) · [tests/canary.py](tests/canary.py) | 独立的flask-app-v2与Service，按权重分流，响应头和Pod相互核对 |
| 网络隔离 | [02-policy.yaml](02-policy.yaml) · [tests/check-policy.sh](tests/check-policy.sh) | 普通客户端仍能读业务健康页，直连Redis被拦截。Flask可以读写 |
| Kubernetes Dashboard | [dashboard.sh](dashboard.sh) · [dashboard-reader.yaml](dashboard-reader.yaml) | 临时只读身份查看部署和Pod，不允许读取Secret或删除Pod |
| CSI存储 | [01-redis.yaml](01-redis.yaml) · [tests/volume.sh](tests/volume.sh) | Longhorn动态分配卷，原卷重挂保留最新状态，快照恢复卷保留旧标记 |
| 业务指标 | [app/serve.py](app/serve.py) · [05-monitor.yaml](05-monitor.yaml) | prometheus_client输出计数器和延迟直方图，ServiceMonitor每5秒抓取 |
| 负载通知 | [station/inbox.py](station/inbox.py) · [07-station.yaml](07-station.yaml) | PrometheusRule经Alertmanager发送触发和恢复两种Webhook，站点落库 |
| QPS伸缩 | [06-adapter.yaml](06-adapter.yaml) · [hpa-qps.yaml](hpa-qps.yaml) · [tests/compare.py](tests/compare.py) | 按Pod发布http_requests_per_second，用同节拍ApacheBench对照CPU组 |

节点为 `openstack-vm`，内网地址为 `192.168.80.134`。Windows双击本地完整包的“打开课程网站.cmd”，浏览器会为新版标签单独添加 `X-Canary: always`。该配置只对项目Chrome窗口生效。也可在Ubuntu直接运行以下命令，无需改系统DNS。

```bash
ip=192.168.80.134
host=plus.delivery.example.com
curl -fsS --noproxy '*' --resolve "$host:80:$ip" "http://$host/version"
curl -fsS --noproxy '*' --resolve "$host:80:$ip" -H 'X-Canary: always' "http://$host/version"
curl -fsS --noproxy '*' --resolve "$host:80:$ip" "http://$host/station/data" | jq
curl -fsS --noproxy '*' -H 'Host: status.delivery.example.com' "http://$ip/station/events" | jq
```

| 浏览器入口 | 用途 |
|---|---|
| http://delivery.example.com/ | 原快递系统和原实验数据 |
| http://plus.delivery.example.com/ | 业务首页，日常灰度权重为0 |
| http://plus.delivery.example.com/station | 只读请求曲线、各副本速率、Webhook记录 |
| http://status.delivery.example.com/ | 直接进入同一监控服务 |

两个Deployment复用同一镜像并通过RELEASE开关选择代码路径。v1保留登记和查询。v2在首页用Redis有序集合的基数显示待取件数，并提供运行状态入口。版本和实际副本从X-Release、X-Served-By及/version交叉核对。指标端口9101和回调端口9096均不经Ingress公开。Webhook入站策略仅允许本命名空间的Alertmanager。站点使用告警指纹、开始时间和状态联合去重，保留恢复记录。重复试验的告警标签相同，指纹可以相同，应同时核对每次的开始时间。

## 只读看板和监控

控制面页面不通过公网或固定NodePort暴露。Ubuntu本机每个端口转发使用独立终端，结束后按Ctrl+C。Windows可在MobaXterm的Tunneling中建立本地转发，SSH服务器填原节点，远程目标填127.0.0.1和对应端口。仅绑定本地回环地址。也可以通过SSH把Windows本地端口直接转发到服务对应的集群IP。

```bash
kubectl -n kubernetes-dashboard port-forward --address 127.0.0.1 svc/kubernetes-dashboard-kong-proxy 18443:443
kubectl -n delivery-plus port-forward --address 127.0.0.1 svc/parcel-prom 19090:9090
kubectl -n delivery-plus port-forward --address 127.0.0.1 svc/parcel-alertmanager 19093:9093
```

在单独的受信终端运行 `kubectl -n delivery-plus create token course-viewer --duration=10m`，仅在本地Dashboard登录页使用，关闭终端前清除显示。不要截图或把令牌放进命令行URL、文件和Git。核对连接指向自己的实验节点及自签名网关，再访问以下页面。

- https://127.0.0.1:18443/#/deployment?namespace=delivery-plus
- https://127.0.0.1:18443/#/pod?namespace=delivery-plus
- http://127.0.0.1:19090/targets
- http://127.0.0.1:19090/alerts
- http://127.0.0.1:19093/#/alerts

Dashboard及Ingress NGINX沿用课程指定技术，只在专用实验内网运行。不要在共享或生产集群中直接安装此套控制器。Dashboard只读角色可查看本命名空间工作负载及必要的节点和命名空间清单。界面可能显示无权查看其他资源的提示，无须授予管理员权限。

## 从实验四复现

已安装的节点在开机后执行 `cd ~/k8s-advanced/innovation && bash resume.sh`。该脚本尝试启动iSCSI，再调用原目录的恢复脚本，临时停用冲突的DevStack服务，等待控制面和存储就绪，最后执行只读检查。单独运行 `bash verify.sh` 不会改变Kubernetes资源。保留原Kubernetes和项目数据备份，原卷与本实验新卷完全分开。

以下仅用于尚未安装扩展的同规格专用节点。先按照[主说明](../README.md)完成原应用和入口，确认Docker及containerd中有delivery-lab-wsgi:3.0.2和redis:7-alpine。节点需具备原实验的Calico、Metrics Server、kubectl、Docker、ctr、crictl、jq、curl、OpenSSL、ab及open-iscsi。该机是单节点，应用镜像只导入此节点的k8s.io命名空间。外部清单、Helm包和Python依赖存放于项目目录外，下载后验证SHA-256。镜像还需能从对应仓库拉取，离线时需事先按清单导入。

```bash
cd ~/k8s-advanced/innovation
bash prerequisites.sh
bash snapshot-controller.sh
bash storage-install.sh
bash operator.sh
bash dashboard.sh
bash build.sh
kubectl -n delivery-plus rollout status deploy/prometheus-operator --timeout=240s
kubectl apply -f 05-monitor.yaml
bash adapter.sh
bash storage-ready.sh
kubectl apply -f 01-redis.yaml
bash station.sh
kubectl -n delivery-plus rollout status deploy/redis --timeout=300s
kubectl -n delivery-plus rollout status deploy/station --timeout=300s
bash volume-health.sh
bash tests/check-policy.sh before
kubectl apply -f 02-policy.yaml
kubectl apply -f 03-app.yaml
kubectl apply -f hpa-cpu.yaml
kubectl -n delivery-plus rollout status deploy/flask-app --timeout=120s
kubectl -n delivery-plus rollout status deploy/flask-app-v2 --timeout=120s
bash tests/check-policy.sh after
kubectl apply -f 04-ingress.yaml
python3 -B tests/routes.py
bash monitor-check.sh
bash tests/validate.sh
```

- 首次安装监控后，等待Prometheus发现端点、积累采样和Adapter发布指标。若监控检查提示样本不足，查看targets和 `kubectl get apiservice`，不要重复安装控制器。扩容过程中会有新的抓取目标，等待几个采集周期再读各副本速率。
- iSCSI、CSI驱动、引擎与实例管理器均需就绪。PVC进入Bound仅表示完成绑定，还要检查卷为attached和healthy、Redis返回PONG。存储类course-longhorn为非默认类，1Gi、RWO、Retain。实验使用单副本块存储，不能替代异机备份或验证跨节点容灾。
- 安装脚本会创建集群级资源及APIService，只适用于此专有节点。不要覆盖其他团队的Longhorn、Prometheus Operator、快照控制器或自定义指标API。证书和Helm缓存位于项目之外。

## 复测顺序

### 1. 存储恢复

仅在新建的delivery-plus空库演示一次。登记一件合成包裹，使用自拟测试号码，货架填“T区-04层”。在另一版本用尾号核对取件码，保留待取状态。窗口内暂停登记和取件。测试会短暂重启该命名空间的Redis，并把快照挂在独立的恢复卷上。

```bash
bash tests/volume.sh snap
bash tests/volume.sh restart
bash tests/volume.sh restore
bash tests/volume.sh check
```

保存快照时写入before，快照可用后再写入after。原实例重建后Pod的UID变动、PV不变。恢复卷有另一个PV，复核相同包裹与旧标记后把隔离的恢复实例缩至0。再次演示优先使用check或restore，脚本保护现存快照。恢复实例没有对外Service。

### 2. 灰度与回退

```bash
bash tests/start.sh canary
tail -n 12 ~/course-1224/proof/canary.log
```

用不带指定版本头的独立连接访问/version。按0、10、30、50、100、0的百分比切换，每档等待5秒，按每秒27次发送1000个请求。每条记录同时检查状态、版本和副本。中间档按四个二项标准差做异常筛查，0和100两档需精确命中。进程正常结束或捕获中断时将权重恢复为0。异常掉电后先确认没有活动压测，必要时用 `kubectl -n delivery-plus annotate ingress parcel-canary nginx.ingress.kubernetes.io/canary-weight=0 --overwrite` 恢复。不要在计数时手动访问测试地址。

### 3. 同负载比较

先等上一步日志末行显示exit=0。每轮仅在上轮结束后启动，原始记录保存在 `~/course-1224/proof`。一个HPA轮流加载两种策略，上下限2和6，缩容稳定窗口30秒。两组都只调节v1。每轮空载30秒，连续90秒每秒启动一批72个请求，并发4，随后再观察105秒。每3秒读取一次伸缩和通知状态。CPU以100m请求量的50%为目标。QPS用20秒速率窗口，每个稳定版副本目标15次/秒。全站总速率连续10秒超过35次/秒触发通知，阈值与弹性策略独立。

```bash
bash tests/start.sh cpu1
tail -n 6 ~/course-1224/proof/cpu1.log
# 等日志显示 exit=0 后再执行下一组
bash tests/start.sh qps1
tail -n 6 ~/course-1224/proof/qps1.log
# 两次均成功后，以相反和原有顺序各重复一次
bash tests/repeat.sh
python3 -B tests/review.py
bash verify.sh
```

首次部署后若只需演示最终配置，可在监控就绪后执行 `kubectl apply -f hpa-qps.yaml`，等到HPA能读到数值后再运行verify.sh。清单逐个应用，禁止把两个HPA文件同时作为独立控制器使用。

单组观察可以选择未用过的cpu4或qps4等编号。试验脚本为本地课设节点限制了目标、并发、持续时间与请求频率，并通过锁避免重复负载。已存在的同名记录不会被直接覆盖。独立复算脚本读取逐请求TSV、批次CSV、HPA采样、通知和灰度原始记录。在本地解压后的材料中也可以将“实验数据/创新实测”作为参数。压测完成后如需恢复默认演示状态，应用hpa-qps.yaml并检查权重为0。

## 使用的上游资料

- [Ingress NGINX 金丝雀配置](https://github.com/kubernetes/ingress-nginx/blob/main/docs/examples/canary/README.md)
- [Longhorn](https://github.com/longhorn/longhorn/releases/tag/v1.8.2) 与 [CSI 外部快照控制器](https://github.com/kubernetes-csi/external-snapshotter/tree/v8.2.0)
- [Kubernetes Dashboard](https://github.com/kubernetes/dashboard) 与 [Kubernetes HPA](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)
- [Prometheus Operator](https://prometheus-operator.dev/docs/developer/getting-started/) 与 [Prometheus Python client](https://github.com/prometheus/client_python)
- [Alertmanager 配置](https://prometheus.io/docs/alerting/latest/configuration/) 与 [Prometheus Adapter 指标规则](https://github.com/kubernetes-sigs/prometheus-adapter/blob/master/docs/config.md)
