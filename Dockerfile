FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app/ app/
COPY keywords.txt .
RUN useradd -r -u 10001 app && mkdir /data && chown app /data
USER app
ENV PYTHONUNBUFFERED=1
CMD ["python", "app/main.py"]
