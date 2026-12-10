"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const telegram = window.Telegram && window.Telegram.WebApp;
  const initData = telegram && telegram.initData;
  const query = new URLSearchParams(location.search);
  let wave = query.get("wave") || "";
  let current = null;
  let copyValue = "";
  let flight = false;
  let revision = 0;
  let toastTimer;
  const messages = {
    invalid_username: "Ник должен содержать 3–32 латинские буквы, цифры или знак _.",
    username_unavailable: "Этот ник уже занят. Попробуйте другой.",
    username_locked: "За вашим профилем уже закреплён другой ник. Обновите приглашение.",
    capacity_reached: "Все места уже заняты. Следите за следующей волной.",
    playtest_not_started: "Этот этап ещё не начался. Проверьте даты плейтеста.",
    playtest_ended: "Этот плейтест завершён. Спасибо, что были с нами.",
    activation_required: "Сначала активируйте персональный ключ в игре.",
    too_many_requests: "Подождите немного, прежде чем повторить запрос.",
    platform_unavailable: "Не удалось закрепить ник. Попробуйте ещё раз — место пока не занято.",
    telegram_auth_required: "Закройте это окно и откройте приглашение заново через бота.",
    miniapp_unavailable: "Приглашения скоро откроются. Загляните чуть позже.",
    playtest_not_found: "Эта волна не найдена. Откройте актуальное приглашение у бота.",
  };
  const date = (value) => new Intl.DateTimeFormat("ru", {
    day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
  }).format(new Date(value * 1000));

  if (telegram) {
    telegram.ready();
    telegram.expand();
    try { telegram.setHeaderColor("#121014"); telegram.setBackgroundColor("#121014"); } catch (_) {}
  }

  function toast(message) {
    $("toast").textContent = message;
    $("toast").hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { $("toast").hidden = true; }, 3500);
  }

  function busy(value) {
    flight = value;
    for (const id of ["enroll-button", "login-button", "wave", "retry-button"]) $(id).disabled = value;
    $("enroll-button").textContent = value ? "Закрепляем ваше место…" : "Получить приглашение";
    $("login-button").textContent = value ? "Получаем код…" : "Получить код входа";
  }

  async function api(path, body) {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 25000);
    try {
    const response = await fetch("api/" + path, {
      method: body ? "POST" : "GET",
      headers: { "Authorization": "tma " + initData, ...(body ? {"Content-Type": "application/json"} : {}) },
      body: body ? JSON.stringify(body) : undefined,
      cache: "no-store",
      signal: controller.signal,
    });
    const result = await response.json();
    if (!response.ok) {
      const error = new Error(messages[result.detail] || "Не удалось открыть приглашение. Попробуйте ещё раз.");
      error.status = response.status;
      throw error;
    }
    return result;
    } catch (error) {
      if (error.status) throw error;
      throw new Error("Проверьте соединение и попробуйте ещё раз.");
    } finally { clearTimeout(timeout); }
  }

  function unavailable(title, text, retry) {
    $("registration").hidden = true;
    $("invitation").hidden = true;
    $("loading").hidden = true;
    $("unavailable").hidden = false;
    $("unavailable-title").textContent = title;
    $("unavailable-copy").textContent = text;
    $("retry-button").hidden = !retry;
  }

  function render(data) {
    current = data;
    $("loading").hidden = true;
    $("unavailable").hidden = true;
    $("registration").hidden = true;
    $("invitation").hidden = true;
    const info = data.wave;
    if (!info) {
      unavailable("Новая история — скоро", "Мы готовим следующую волну. Приглашение появится здесь, когда откроется набор.", true);
      return;
    }
    wave = info.id;
    const options = data.waves.slice();
    if (!options.some((item) => item.id === wave)) options.push({id:wave, title:info.title});
    $("wave").replaceChildren(...options.map((item) => {
      const option = document.createElement("option");
      option.value = item.id; option.textContent = item.title; return option;
    }));
    $("wave").value = wave;
    $("wave-picker").hidden = options.length <= 1;
    $("wave-title").textContent = info.title;
    $("wave-info").hidden = false;
    $("capacity-count").textContent = info.issued + (info.capacity == null ? "" : " / " + info.capacity);
    $("capacity-progress").max = info.capacity || Math.max(info.issued, 1);
    $("capacity-progress").value = info.issued;
    $("period").textContent = date(info.starts_at) + " — " + date(info.ends_at);
    $("download").hidden = !data.download_url;
    if (data.download_url) $("download").href = data.download_url;
    copyValue = "";
    $("form-error").hidden = true;
    $("login-error").hidden = true;

    if (data.invitation && data.username) {
      const pass = data.invitation;
      $("invitation").hidden = false;
      $("player-name").textContent = data.username;
      $("invitation-number").textContent = "№ " + String(pass.number).padStart(4, "0");
      $("pass-status").textContent = info.phase === "ended" ? "Завершён" : pass.is_used ? "Активировано" : "Место за вами";
      copyValue = pass.login_code || pass.code || "";
      $("key-label").textContent = pass.login_code ? "ОДНОРАЗОВЫЙ КОД ВХОДА" : "КЛЮЧ ДОСТУПА";
      $("access-key").textContent = copyValue || (info.phase === "ended" ? "До следующей волны" : "Ключ активирован");
      $("key-hint").textContent = pass.login_code
        ? "Действует до " + new Intl.DateTimeFormat("ru", {hour:"2-digit", minute:"2-digit"}).format(new Date(pass.login_expires_at * 1000))
        : info.phase === "ended" ? "Это приглашение останется частью вашей истории."
        : pass.is_used ? "Для возвращения в игру получите новый код ниже." : "Персональный. Активируется один раз.";
      $("copy-button").hidden = !copyValue;
      $("copy-label").textContent = pass.login_code ? "Скопировать код входа" : "Скопировать ключ";
      $("login-button").hidden = !pass.is_used || info.phase !== "active" || Boolean(pass.login_code);
      $("entry-help").textContent = info.phase === "ended" ? "Спасибо, что стали частью раннего Cursed Grid."
        : "В игре откройте «Закрытый плейтест» и вставьте " + (pass.login_code ? "код входа." : "ключ. До встречи за доской.");
      return;
    }
    if (info.phase === "ended") {
      unavailable("Эта партия завершена", "Набор на эту волну закрыт. Следите за следующими приглашениями у бота.", false);
    } else if (info.phase === "upcoming") {
      unavailable("Ваш ход — скоро", "Выдача приглашений на эту волну ещё не началась. Возвращайтесь позже.", false);
    } else if (info.capacity != null && info.issued >= info.capacity) {
      unavailable("Все места за доской заняты", "Приглашения этой волны уже разобрали. Следующая история начнётся здесь же.", false);
    } else {
      $("registration").hidden = false;
      if (data.username) $("username").value = data.username;
      $("username").readOnly = Boolean(data.username);
      $("username-hint").textContent = data.username ? "Ваш постоянный ник в Cursed Grid" : "3–32 латинские буквы, цифры и знак _";
    }
  }

  async function load(quiet) {
    if (flight) return;
    const request = ++revision;
    try {
      const result = await api("state" + (wave ? "?wave=" + encodeURIComponent(wave) : ""));
      if (request === revision) render(result);
    } catch (error) {
      if (request !== revision) return;
      if (quiet && current && error.status !== 401) return;
      unavailable(error.status === 401 ? "Откройте приглашение заново" : "Не удалось открыть пропуск",
        error.message || "Проверьте соединение и попробуйте ещё раз.", error.status !== 401);
    }
  }

  $("enroll-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (flight) return;
    const username = $("username").value.trim().toLowerCase();
    if (!/^[a-z0-9_]{3,32}$/.test(username)) {
      $("form-error").textContent = messages.invalid_username; $("form-error").hidden = false; return;
    }
    ++revision; busy(true); $("form-error").hidden = true;
    try {
      render(await api("enroll", {wave, username}));
      if (telegram && telegram.HapticFeedback) telegram.HapticFeedback.notificationOccurred("success");
    } catch (error) {
      $("form-error").textContent = error.message || "Проверьте соединение и повторите попытку.";
      $("form-error").hidden = false;
    } finally { busy(false); }
  });
  $("username").addEventListener("input", () => { $("form-error").hidden = true; });
  $("copy-button").addEventListener("click", async () => {
    if (!copyValue) return;
    try { await navigator.clipboard.writeText(copyValue); toast("Скопировано. До встречи в игре."); }
    catch (_) {
      const selection = window.getSelection();
      const range = document.createRange(); range.selectNodeContents($("access-key"));
      selection.removeAllRanges(); selection.addRange(range);
      toast("Выделили ключ. Нажмите и удерживайте, чтобы скопировать.");
    }
  });
  $("login-button").addEventListener("click", async () => {
    if (flight) return;
    ++revision; busy(true);
    try { render(await api("login", {wave})); }
    catch (error) { $("login-error").textContent = error.message; $("login-error").hidden = false; }
    finally { busy(false); }
  });
  $("wave").addEventListener("change", () => { wave = $("wave").value; current = null; load(false); });
  $("retry-button").addEventListener("click", () => load(false));
  $("download").addEventListener("click", (event) => {
    if (telegram) { event.preventDefault(); telegram.openLink($("download").href); }
  });
  if (!initData) {
    unavailable("Ваш пропуск — в Telegram", "Откройте мини-приложение кнопкой «Открыть приглашение» в нашем боте. Так мы узнаем вас и сохраним ваше место.", false);
  } else {
    load(false);
    setInterval(() => { if (!document.hidden && current) load(true); }, 20000);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) load(true); });
  }
})();
