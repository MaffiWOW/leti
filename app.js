// ===== Настройки =====
// Ссылка на твой Telegram-канал (поменяй YOUR_CHANNEL на своё имя канала)
const TELEGRAM_URL = 'https://t.me/leti_iz_tallinna';

// Файл со сделками, который создаёт скрипт scripts/fetch_deals.py
const DEALS_FILE = 'data/deals.json';

let allDeals = [];
let currentOrigin = 'all';

// ===== Вспомогательные функции =====

// "2027-03-12" -> "12 марта"
function formatDate(isoDate) {
  if (!isoDate) return '';
  const d = new Date(isoDate.slice(0, 10) + 'T12:00:00');
  return d.toLocaleDateString('ru-RU', { day: 'numeric', month: 'long' });
}

// Защита от HTML внутри текста (на всякий случай)
function escapeHtml(text) {
  return String(text)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function transfersText(n) {
  if (n === 0) return 'прямой рейс';
  if (n === 1) return '1 пересадка';
  return n + ' пересадки';
}

function capitalize(text) {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

// ===== Рисуем карточки =====
function renderCards() {
  const cardsBox = document.getElementById('cards');
  const emptyText = document.getElementById('empty');

  const deals = allDeals.filter(d => currentOrigin === 'all' || d.origin === currentOrigin);

  cardsBox.innerHTML = deals.map(d => `
    <article class="card">
      <div class="card__top">
        <span class="card__route">${escapeHtml(d.origin)} → ${escapeHtml(d.destination)}</span>
        <span class="badge">−${d.saving}%</span>
      </div>
      <div>
        <h3>${escapeHtml(d.city)}</h3>
        <div class="card__info">${escapeHtml(d.country)} · ${formatDate(d.depart)} – ${formatDate(d.return)}</div>
        <div class="card__info">Из: ${escapeHtml(d.origin_name)} · ${transfersText(d.transfers)}</div>
      </div>
      <div class="card__prices">
        <span class="price">${d.price} €</span>
        <span class="usual">${d.usual} €</span>
        <span class="small">туда-обратно</span>
      </div>
      <a class="card__link" href="${escapeHtml(d.link)}" target="_blank" rel="noopener sponsored">Смотреть билеты →</a>
    </article>
  `).join('');

  emptyText.hidden = deals.length > 0;
}

// Первая (самая выгодная) сделка показывается как "пост" на первом экране
function renderPost() {
  const box = document.getElementById('post-body');
  if (allDeals.length === 0) {
    box.innerHTML = '<span class="post__note">Скоро здесь будет лучшая сделка дня.</span>';
    return;
  }
  const d = allDeals[0];
  box.innerHTML = `
    <span class="post__title">${escapeHtml(d.origin_name)} → ${escapeHtml(d.city)} и обратно — ${d.price} €</span>
    <span>Даты: ${formatDate(d.depart)} – ${formatDate(d.return)}<br>${capitalize(transfersText(d.transfers))}</span>
    <span class="post__note">Обычно этот маршрут стоит около ${d.usual} €. Дешёвые места быстро заканчиваются.</span>
    <a class="btn btn--primary" style="align-self:flex-start" href="${escapeHtml(d.link)}" target="_blank" rel="noopener sponsored">Смотреть билеты →</a>
  `;
}

// ===== Фильтры "Все / Таллинн / Рига" =====
function setupFilters() {
  const buttons = document.querySelectorAll('.filter');
  buttons.forEach(btn => {
    btn.addEventListener('click', () => {
      currentOrigin = btn.dataset.origin;
      buttons.forEach(b => b.classList.toggle('is-active', b === btn));
      renderCards();
    });
  });
}

// ===== Загрузка сделок =====
async function loadDeals() {
  const updatedText = document.getElementById('updated');
  try {
    const response = await fetch(DEALS_FILE + '?v=' + Date.now());
    const data = await response.json();

    allDeals = data.deals || [];
    // Самые выгодные — первыми
    allDeals.sort((a, b) => b.saving - a.saving);

    document.getElementById('example-notice').hidden = !data.example;
    if (data.updated) {
      const time = new Date(data.updated).toLocaleString('ru-RU', {
        day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit'
      });
      updatedText.textContent = 'Обновлено: ' + time + '. Цены меняются — проверяй перед покупкой.';
    }
  } catch (error) {
    updatedText.textContent = 'Не удалось загрузить цены. Попробуй обновить страницу.';
    allDeals = [];
  }
  renderCards();
  renderPost();
}

// ===== Старт =====
document.querySelectorAll('.js-telegram').forEach(a => { a.href = TELEGRAM_URL; });
document.getElementById('year').textContent = new Date().getFullYear();
setupFilters();
loadDeals();
