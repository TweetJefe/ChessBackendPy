#!/usr/bin/env python3
"""Запуск серверного стенда и Cloudflare Tunnel без запуска клиента (macOS/Linux)."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

from compose_tools.database import require_external_database


def run(command, **kwargs):
    return subprocess.run(command, check=True, **kwargs)


def setting(path, key, default=None):
    for line in path.read_text().splitlines():
        name, separator, value = line.partition("=")
        if separator and name.strip() == key:
            return value.strip().strip("\"'")
    return default


def save_game_url(path, url, key="PUBLIC_GAME_SERVER_URL"):
    lines = path.read_text().splitlines(keepends=True)
    replacement = f"{key}={url}\n"
    found = False
    for index, line in enumerate(lines):
        if line.partition("=")[0].strip() == key:
            if found:
                raise RuntimeError(f"В {path} несколько записей {key}")
            lines[index] = replacement
            found = True
    if not found:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines.append(replacement)
    # Не оставляем наполовину записанный env-файл и сохраняем его права доступа.
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".compose-env-")
    try:
        with os.fdopen(descriptor, "w") as output:
            os.fchmod(output.fileno(), path.stat().st_mode & 0o777)
            output.write("".join(lines))
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def http_json(url, ca=None, invalid_login=False):
    command = ["curl", "--silent", "--show-error", "--max-time", "5",
               "--write-out", "\n%{http_code}"]
    if ca:
        command += ["--cacert", str(ca)]
    if invalid_login:
        command += ["--header", "Content-Type: application/json", "--data", "{}"]
    reply = run(command + [url], capture_output=True, text=True)
    body, status = reply.stdout.rsplit("\n", 1)
    return int(status), json.loads(body)


def wait_ready(url, process=None, ca=None, timeout=90):
    deadline = time.monotonic() + timeout
    last_error = "сервис ещё не готов"
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            raise RuntimeError("Cloudflare Tunnel завершился раньше времени")
        try:
            status, body = http_json(url, ca)
            if status == 200 and isinstance(body, dict) and (
                body.get("status") == "ready" or body.get("ready") is True
            ):
                return
            last_error = f"HTTP {status}, сервис ещё не готов"
        except (subprocess.CalledProcessError, ValueError) as error:
            last_error = str(error)
        time.sleep(1)
    raise RuntimeError(f"Не дождались {url}: {last_error}")


def tunnel_url(process, log_path, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Cloudflare Tunnel завершился. Журнал: {log_path}")
        match = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com\b", log_path.read_text())
        if match:
            return match.group()
        time.sleep(0.25)
    raise RuntimeError(f"Cloudflare не выдал адрес за {timeout} секунд. Журнал: {log_path}")


def check_login(url):
    try:
        status, body = http_json(url + "/v1/auth/login", invalid_login=True)
    except ValueError:
        raise RuntimeError("Туннель вернул пустой или некорректный ответ авторизации "
                           "(ожидается HTTP 422 с JSON)") from None
    if status != 422 or not isinstance(body, dict) or "detail" not in body:
        raise RuntimeError("Туннель не возвращает корректный JSON авторизации (ожидается HTTP 422)")


def check_miniapp(url):
    status, body = http_json(url + "/playtest/api/state")
    if status != 401 or not isinstance(body, dict) or body.get("detail") != "telegram_auth_required":
        raise RuntimeError("Мини-апп недоступен через Cloudflare")


def configure_tunnel(env_file, environment):
    hostname = setting(env_file, "CLOUDFLARE_HOSTNAME", "")
    token = env_file.parent / "secrets/cloudflare_tunnel_token"
    if not hostname:
        if token.exists():
            raise RuntimeError(f"Укажите CLOUDFLARE_HOSTNAME в {env_file} для постоянного туннеля")
        return None
    if not re.fullmatch(r"(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}", hostname):
        raise RuntimeError("CLOUDFLARE_HOSTNAME должен содержать только доменное имя без протокола и пути")
    if not token.is_file() or not token.read_bytes().strip():
        raise RuntimeError(f"Сохраните токен туннеля в {token}")
    # Compose монтирует файл с хоста. Для доступа к секрету 0600 нужен UID владельца.
    environment["CLOUDFLARED_UID"] = str(token.stat().st_uid)
    environment["PUBLIC_GAME_SERVER_URL"] = f"wss://{hostname}/ws"
    environment["PLAYTEST_PUBLIC_URL"] = f"https://{hostname}/playtest/"
    return f"https://{hostname}"


def serve(args):
    backend = args.backend_dir.expanduser().resolve()
    env_file = backend / ".local/docker/compose.env"
    ca = backend / ".local/docker/secrets/ca.crt"
    for command in ("docker", "curl"):
        if shutil.which(command) is None:
            raise RuntimeError(f"Не найдена команда {command}")
    for path in (backend / "compose.yaml", env_file, ca):
        if not path.is_file():
            raise RuntimeError(f"Не найден {path}. Нужен уже настроенный серверный стенд.")
    require_external_database(env_file.parent / "secrets/database_url")

    compose = ["docker", "compose", "--env-file", str(env_file),
               "-f", str(backend / "compose.yaml")]
    if args.playtest:
        compose += ["-f", str(backend / "compose.playtest.yaml")]
    # Значения env-файла должны иметь приоритет над старым export в терминале.
    environment = os.environ.copy()
    for key in ("PUBLIC_GAME_SERVER_URL", "COMPOSE_PROJECT_NAME", "HTTPS_PORT", "MATCH_SECONDS",
                "PLAYTEST_PUBLIC_URL", "PLAYTEST_DOWNLOAD_URL", "PLAYTEST_DEFAULT_WAVE"):
        value = setting(env_file, key)
        if value is not None:
            environment[key] = value
    public_url = configure_tunnel(env_file, environment)
    if public_url:
        compose += ["-f", str(backend / "compose.cloudflare.yaml")]
    elif shutil.which("cloudflared") is None:
        raise RuntimeError("Для Quick Tunnel нужен cloudflared (на Mac: brew install cloudflared)")
    port = int(setting(env_file, "HTTPS_PORT", "8443"))
    project = setting(env_file, "COMPOSE_PROJECT_NAME", "mobachess-local")
    run(["docker", "info"], stdout=subprocess.DEVNULL)
    run(compose + ["config", "--quiet"], cwd=backend, env=environment)
    if args.check:
        print("Команды, Compose-конфигурация и локальный сертификат найдены. Docker доступен.")
        return

    lock_path = env_file.parent / "server-launch.lock"
    with lock_path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Этот стенд уже запущен другим экземпляром скрипта") from None

        start = compose + ["up", "-d", "--wait", "--wait-timeout", "180"]
        if not args.no_build:
            start += ["--build"]
        services = ["backend", "game", "proxy", "monitor"]
        local = f"https://localhost:{port}"
        if public_url:
            services.append("cloudflared")
            if args.playtest:
                services.append("playtest")
            run(start + services, cwd=backend, env=environment)
            wait_ready(local + "/health/ready", ca=ca)
            wait_ready(local + "/game-health/health/ready", ca=ca)
            print(f"Проверка {public_url}. В Cloudflare нужен маршрут к http://proxy:80", flush=True)
            wait_ready(public_url + "/health/ready")
            wait_ready(public_url + "/game-health/health/ready")
            check_login(public_url)
            if args.playtest:
                check_miniapp(public_url)
                run(start + ["--no-deps", "playtest-bot"], cwd=backend, env=environment)
                print(f"Мини-апп: {environment['PLAYTEST_PUBLIC_URL']}")
            print(f"Стенд готов: {public_url}. Туннель работает в Docker, терминал можно закрыть.")
            return

        # Временный туннель на хосте для стендов без домена.
        old_tunnels = run(["docker", "ps", "-aq", "--filter",
                           f"label=com.docker.compose.project={project}", "--filter",
                           "label=com.docker.compose.service=cloudflared"],
                          capture_output=True, text=True).stdout.split()
        for container in old_tunnels:
            run(["docker", "update", "--restart=no", container])
            run(["docker", "stop", container])

        print("Запуск backend, game server и прокси…", flush=True)
        run(start + services, cwd=backend, env=environment)
        wait_ready(local + "/health/ready", ca=ca)
        wait_ready(local + "/game-health/health/ready", ca=ca)

        log_path = env_file.parent / "cloudflared-terminal.log"
        process = None
        try:
            with log_path.open("w") as log:
                process = subprocess.Popen([
                    "cloudflared", "tunnel", "--no-autoupdate", "--url", local,
                    "--origin-ca-pool", str(ca), "--http-host-header", "localhost",
                ], stdout=log, stderr=subprocess.STDOUT)
                url = tunnel_url(process, log_path)
                print(f"Проверка туннеля: {url}", flush=True)
                wait_ready(url + "/health/ready", process)
                wait_ready(url + "/game-health/health/ready", process)
                check_login(url)

                game_url = url.replace("https://", "wss://", 1) + "/ws"
                save_game_url(env_file, game_url)
                environment["PUBLIC_GAME_SERVER_URL"] = game_url
                if args.playtest:
                    miniapp_url = url + "/playtest/"
                    save_game_url(env_file, miniapp_url, "PLAYTEST_PUBLIC_URL")
                    environment["PLAYTEST_PUBLIC_URL"] = miniapp_url
                print("Обновление игрового адреса в backend…", flush=True)
                run(compose + ["up", "-d", "--no-deps", "--force-recreate", "--wait",
                               "--wait-timeout", "90", "backend"], cwd=backend, env=environment)
                wait_ready(url + "/health/ready", process)
                wait_ready(url + "/game-health/health/ready", process)
                if args.playtest:
                    print("Обновление адреса мини-аппа и кнопки Telegram-бота…", flush=True)
                    run(compose + ["up", "-d", "--no-deps", "--force-recreate", "--wait",
                                   "--wait-timeout", "90", "playtest", "playtest-bot"],
                        cwd=backend, env=environment)
                    check_miniapp(url)
                    print(f"Мини-апп: {miniapp_url}", flush=True)
                print(f"\nСерверный стенд готов. Адрес для клиентов:\n{url}\n"
                      f"\nЖурнал туннеля: {log_path}\n"
                      "Терминал оставьте открытым. Ctrl+C остановит только туннель;\n"
                      "Docker-сервисы и данные останутся. Клиент запускается отдельно.", flush=True)
                while process.poll() is None:
                    time.sleep(0.5)
                raise RuntimeError(f"Cloudflare Tunnel завершился. Журнал: {log_path}")
        finally:
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend-dir", type=Path,
                        default=Path(__file__).resolve().parents[1],
                        help="Каталог backend (по умолчанию корень этого проекта)")
    parser.add_argument("--no-build", action="store_true", help="Использовать существующие Docker-образы")
    parser.add_argument("--check", action="store_true", help="Проверить настройки без запуска и перезапуска")
    parser.add_argument("--playtest", action="store_true",
                        help="Запустить мини-апп и Telegram-бота")
    args = parser.parse_args()
    try:
        serve(args)
    except KeyboardInterrupt:
        print("\nЗапуск остановлен. Docker-сервисы не удалены.")
        return 130
    except (RuntimeError, OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Ошибка запуска: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
