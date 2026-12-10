FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN useradd -m -u 1000 user
WORKDIR /home/user/app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --chown=user app ./app
RUN mkdir -p /home/user/app/.cache && chown -R user:user /home/user/app
USER user
ENV HOME=/home/user RULE_CACHE_PATH=/home/user/app/.cache/rule_cache.json
EXPOSE 7860
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-7860} --workers 1"]
