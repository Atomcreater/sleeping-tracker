"use strict";

const byId = (id) => document.getElementById(id);
const app = window.Telegram?.WebApp;
const buttons = [...document.querySelectorAll("[data-days]")];
const formatter = new Intl.DateTimeFormat("ru", { day: "numeric", month: "short", timeZone: "UTC" });
let pending;

function duration(minutes) {
  if (minutes === null) return "—";
  return `${Math.floor(minutes / 60)} ч ${String(minutes % 60).padStart(2, "0")} мин`;
}

function dayLabel(day) {
  return formatter.format(new Date(`${day}T00:00:00Z`));
}

function showStatus(text) {
  byId("status").textContent = text;
  byId("status").hidden = !text;
}

function render(data) {
  byId("subtitle").textContent = `Часовой пояс · ${data.timezone}`;
  byId("average").textContent = duration(data.average_minutes);
  byId("goal").textContent = `Цель · ${duration(data.goal_minutes)}`;
  byId("bedtime").textContent = data.average_start ?? "—";
  byId("wake").textContent = data.average_end ?? "—";

  const calendar = Object.entries(data.calendar);
  const ceiling = Math.max(1, data.goal_minutes, ...calendar.map(([, value]) => value ?? 0));
  const chart = byId("chart");
  chart.parentElement.style.setProperty("--chart-min", `${calendar.length * 7}px`);
  chart.replaceChildren(...calendar.map(([day, minutes]) => {
    const bar = document.createElement("span");
    bar.className = minutes === null ? "bar missing" : minutes >= data.goal_minutes ? "bar goal" : "bar";
    bar.style.setProperty("--height", `${100 * (minutes ?? 0) / ceiling}%`);
    bar.title = `${dayLabel(day)} · ${minutes === null ? "нет записи" : duration(minutes)}`;
    return bar;
  }));
  byId("first-day").textContent = dayLabel(calendar[0][0]);
  byId("last-day").textContent = dayLabel(calendar.at(-1)[0]);
  const measured = calendar.filter(([, value]) => value !== null).length;
  byId("chart-summary").textContent = `Дней с записями: ${measured} из ${calendar.length} · Дефицит: ${duration(data.deficit_minutes)}`;

  byId("records").replaceChildren(...data.history.map((entry) => {
    const row = document.createElement("tr");
    for (const value of [dayLabel(entry.day), entry.start, entry.end, duration(entry.minutes)]) {
      const cell = row.insertCell();
      cell.textContent = value;
    }
    return row;
  }));
  byId("empty").hidden = data.history.length > 0;
  byId("history").hidden = data.history.length === 0;
}

async function load(days) {
  pending?.abort();
  const controller = new AbortController();
  pending = controller;
  showStatus("Загружаем дневник…");
  try {
    const response = await fetch(`/api/dashboard?days=${days}`, {
      headers: { Authorization: `tma ${app.initData}` },
      cache: "no-store",
      signal: controller.signal,
    });
    if (response.status === 401) {
      showStatus("Сеанс истёк. Закрой дневник и открой его заново через бота.");
      byId("dashboard").hidden = true;
      return;
    }
    if (!response.ok) throw new Error("Сервис временно недоступен.");
    const data = await response.json();
    if (controller.signal.aborted) return;
    render(data);
    buttons.forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.days === days)));
    showStatus("");
  } catch (error) {
    if (error.name !== "AbortError") showStatus("Не удалось загрузить данные. Выбери период, чтобы повторить.");
  }
}

if (app?.initData) {
  app.ready();
  app.expand();
  byId("dashboard").hidden = false;
  buttons.forEach((button) => button.addEventListener("click", () => load(button.dataset.days)));
  load("7");
} else {
  showStatus("Открой личный чат с ботом и отправь /dashboard, чтобы войти через Telegram.");
}
