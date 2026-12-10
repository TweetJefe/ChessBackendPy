FROM python:3.12-slim
WORKDIR /app
COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir --no-deps . && useradd --uid 10001 --create-home playtest \
    && mkdir /data && chown playtest:playtest /data
USER playtest
ENV PLAYTEST_DATABASE_PATH=/data/playtests.sqlite3
EXPOSE 8080
CMD ["cg-playtest", "api", "--host", "0.0.0.0", "--port", "8080"]
