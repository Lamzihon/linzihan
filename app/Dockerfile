# 由实验四的本地镜像派生。保留原应用，只增加支持 HTTP/1.1 连接复用的 WSGI 服务。
FROM delivery-app:v1
COPY waitress-3.0.2-py3-none-any.whl /opt/course/
RUN python -m pip install --disable-pip-version-check --no-index --no-cache-dir --no-deps /opt/course/waitress-3.0.2-py3-none-any.whl \
 && python -c 'from importlib.metadata import version; assert version("waitress") == "3.0.2"'
WORKDIR /app
