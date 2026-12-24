FROM delivery-lab-wsgi:3.0.2
WORKDIR /app
COPY prometheus_client-0.21.1-py3-none-any.whl /tmp/
RUN python -m pip install --no-index --no-cache-dir --no-deps /tmp/prometheus_client-0.21.1-py3-none-any.whl && python -c "from prometheus_client import Counter"
COPY serve.py /opt/innovation/serve.py
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001:10001
CMD ["python","-B","/opt/innovation/serve.py"]
