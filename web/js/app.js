// Global State
let currentTab = 'dashboard';
let selectedPost = null;
let currentLogs = [];
let selectedThreadsPost = null;
let currentThreadsLogs = [];
let selectedXPost = null;
let currentXLogs = [];
let approvalQueueItems = [];
let reviewRequired = true;
let facebookReviewRequired = true;
let threadsReviewRequired = true;
let threadsAccounts = [];

// Clock update
setInterval(() => {
  const now = new Date();
  document.getElementById('headerClock').innerText = now.toLocaleTimeString('vi-VN') + ' UTC+7';
}, 1000);

// Tab switching
function switchTab(tabId) {
  currentTab = tabId;
  document.querySelectorAll('.tab-pane').forEach(el => el.classList.add('hidden'));
  document.querySelectorAll('.nav-btn').forEach(el => {
    el.classList.remove('active-nav', 'text-white', 'bg-dark-hover', 'border-l-4', 'border-brand-500');
    el.classList.add('text-slate-400');
  });

  const activeContent = document.getElementById(`tab-content-${tabId}`);
  if (activeContent) activeContent.classList.remove('hidden');

  const activeBtn = document.getElementById(`nav-${tabId}`);
  if (activeBtn) {
    activeBtn.classList.add('active-nav', 'text-white', 'bg-dark-hover', 'border-l-4', 'border-brand-500');
    activeBtn.classList.remove('text-slate-400');
  }
  if (tabId === 'queue') loadApprovalQueue();
}

async function saveReviewRequired(enabled) {
  await window.pywebview.api.set_setting('review_required', enabled ? '1' : '0');
  reviewRequired = enabled;
  showToast(enabled ? 'Bot sẽ chờ bạn duyệt từng bình luận' : 'Đã cho phép gửi tự động');
}

async function saveFacebookAutoSend(enabled) {
  await window.pywebview.api.set_setting('facebook_review_required', enabled ? '0' : '1');
  facebookReviewRequired = !enabled;
  showToast(enabled ? 'Facebook sẽ tự gửi bình luận phù hợp khi bạn bật bot' : 'Facebook sẽ đưa bình luận vào hàng chờ duyệt');
}

async function saveThreadsAutoSend(enabled) {
  const accountId = document.getElementById('threadsAccountSelect')?.value;
  if (!accountId) return;
  await window.pywebview.api.set_setting(`threads_review_required:${accountId}`, enabled ? '0' : '1');
  threadsReviewRequired = !enabled;
  showToast(enabled ? 'Tài khoản Threads này sẽ tự gửi bình luận khi bot chạy' : 'Tài khoản Threads này sẽ chờ bạn duyệt');
  await loadThreadsAccounts();
}

async function saveThreadsDailyLimit(value) {
  const limit = Math.max(1, Math.min(250, Number.parseInt(value, 10) || 5));
  document.getElementById('inputThreadsDailyLimit').value = String(limit);
  await window.pywebview.api.set_setting('threads_daily_limit', String(limit));
  showToast(`Giới hạn Threads: ${limit}/ngày`);
}

async function loadApprovalQueue() {
  if (!window.pywebview?.api) return;
  try {
    approvalQueueItems = await window.pywebview.api.get_approval_queue() || [];
    const list = document.getElementById('approvalQueueList');
    if (!list) return;
    if (!approvalQueueItems.length) {
      list.innerHTML = '<div class="rounded-xl border border-dark-border bg-dark-card p-5 text-sm text-slate-400">Chưa có đề xuất chờ duyệt.</div>';
      return;
    }
    list.innerHTML = approvalQueueItems.map(item => {
      const id = Number(item.id);
      const review = item.status === 'Cần kiểm tra';
      return `<div class="rounded-xl border border-dark-border bg-dark-card p-4 space-y-2">
        <div class="flex items-center justify-between gap-3 text-xs text-slate-400"><span>${escapeHtml(item.platform.toUpperCase())} · ${escapeHtml(item.status)}${item.page_name ? ' · ' + escapeHtml(item.page_name) : ''}${item.account_label ? ' · ' + escapeHtml(item.account_label) : ''}</span><span>${escapeHtml(item.created_at)}</span></div>
        <p class="text-xs text-slate-400">Bài gốc: ${escapeHtml(item.post_snippet)}</p>
        <p class="text-sm text-slate-100">Bình luận: ${escapeHtml(item.comment_content)}${item.image_sha256 ? ' · Có ảnh đính kèm' : ''}</p>
        ${item.error_message ? `<p class="text-xs text-amber-300">${escapeHtml(item.error_message)}</p>` : ''}
        <div class="flex flex-wrap gap-2">
          <button onclick="openQueuePost(${id})" class="rounded bg-[#252532] px-3 py-1.5 text-xs text-slate-200">Mở bài gốc</button>
          ${review ? `<button onclick="resolveQueuedComment(${id},true)" class="rounded bg-[#3c604f] px-3 py-1.5 text-xs text-white">Đã thấy</button><button onclick="resolveQueuedComment(${id},false)" class="rounded bg-[#4c3339] px-3 py-1.5 text-xs text-white">Chưa thấy</button>` :
            `<button onclick="approveQueuedComment(${id})" class="rounded bg-brand-600 px-3 py-1.5 text-xs text-white">Duyệt & gửi</button><button onclick="rejectQueuedComment(${id})" class="rounded bg-[#4c3339] px-3 py-1.5 text-xs text-white">Bỏ qua</button>`}
        </div>
      </div>`;
    }).join('');
  } catch (error) {
    showToast('Không tải được hàng chờ duyệt', true);
  }
}

async function openQueuePost(id) {
  const item = approvalQueueItems.find(row => Number(row.id) === Number(id));
  if (item) await window.pywebview.api.open_url_external(item.post_url);
}

async function approveQueuedComment(id) {
  showToast('Đang gửi bình luận đã duyệt...');
  const result = await window.pywebview.api.approve_queued_comment(id);
  showToast(result.message, !result.success);
  await loadApprovalQueue();
}

async function rejectQueuedComment(id) {
  const result = await window.pywebview.api.reject_queued_comment(id);
  showToast(result.message, !result.success);
  await loadApprovalQueue();
}

async function resolveQueuedComment(id, wasSent) {
  const result = await window.pywebview.api.resolve_queued_comment(id, wasSent);
  showToast(result.message, !result.success);
  await loadApprovalQueue();
}

// Toast notification
function showToast(msg, isError = false) {
  const toast = document.getElementById('toast');
  toast.innerText = msg;
  toast.classList.remove('hidden', 'border-brand-500', 'border-red-500');
  toast.classList.add(isError ? 'border-red-500' : 'border-brand-500');
  setTimeout(() => toast.classList.add('hidden'), 3500);
}

function renderOperationalStatus(info) {
  if (!info) return;
  for (const [id, value] of Object.entries({
    overviewFacebook: info.facebook,
    overviewThreads: info.threads,
    overviewX: info.x,
    statFacebookStatus: info.facebook,
    statGeminiStatus: info.gemini,
    statPageName: info.page_name || 'Chưa chọn Page',
  })) {
    const element = document.getElementById(id);
    if (element) element.textContent = value || 'Chưa có trạng thái';
  }
  const schedule = info.schedule || {};
  const blocked = schedule.blocked || [];
  const element = document.getElementById('overviewSchedule');
  if (element) element.textContent = schedule.enabled
    ? blocked.length
      ? `Lịch đã bật nhưng ${blocked.join(', ')} cần xác minh. Hãy xử lý trước ${schedule.time}; bot sẽ không đăng trên các tài khoản này khi còn bị giữ.`
      : `Đã hẹn ${schedule.next_date} lúc ${schedule.time}. Bot chưa đăng ngay; chọn “Đăng 1 lượt” nếu muốn chạy thủ công.`
    : 'Lịch đang tắt. Mở tab Threads để chọn nền tảng, tài khoản và giờ đăng.';
}

// Load initial configuration
async function loadConfig() {
  if (!window.pywebview || !window.pywebview.api) return;
  try {
    const settings = await window.pywebview.api.get_settings();
    if (settings) {
      if (document.getElementById('inputTopic')) document.getElementById('inputTopic').value = settings.topic || '';
      if (document.getElementById('inputPersona')) document.getElementById('inputPersona').value = settings.persona || '';
      if (document.getElementById('inputBrand')) document.getElementById('inputBrand').value = settings.brand_mention || '';
      if (document.getElementById('inputKeywords')) document.getElementById('inputKeywords').value = settings.keywords || '';
      if (document.getElementById('inputSpintax')) document.getElementById('inputSpintax').value = settings.spintax_samples || '';
      const secretConfigured = settings.secret_configured || {};
      for (const [key, id] of Object.entries({gemini_api_key: 'inputGeminiKey', telegram_bot_token: 'inputTelegramToken', telegram_chat_id: 'inputTelegramChatId', proxy_string: 'inputProxy'})) {
        const field = document.getElementById(id);
        if (field) {
          field.value = '';
          field.placeholder = secretConfigured[key] ? 'Đã lưu an toàn; nhập giá trị mới để thay thế' : 'Chưa thiết lập';
        }
      }
      if (document.getElementById('inputMinDelay')) document.getElementById('inputMinDelay').value = settings.min_delay || '120';
      if (document.getElementById('inputMaxDelay')) document.getElementById('inputMaxDelay').value = settings.max_delay || '300';
      if (document.getElementById('inputDailyLimit')) document.getElementById('inputDailyLimit').value = settings.daily_limit || '5';
      if (document.getElementById('inputThreadsDailyLimit')) document.getElementById('inputThreadsDailyLimit').value = settings.threads_daily_limit || '5';
      reviewRequired = settings.review_required !== '0';
      if (document.getElementById('inputReviewRequired')) document.getElementById('inputReviewRequired').checked = reviewRequired;
      facebookReviewRequired = (settings.facebook_review_required ?? settings.review_required) !== '0';
      if (document.getElementById('fbAutoSendComments')) document.getElementById('fbAutoSendComments').checked = !facebookReviewRequired;
      if (document.getElementById('inputSessionDuration')) document.getElementById('inputSessionDuration').value = settings.session_duration_minutes || '0';
      if (document.getElementById('inputActiveStart')) document.getElementById('inputActiveStart').value = settings.active_start || '08:00';
      if (document.getElementById('inputActiveEnd')) document.getElementById('inputActiveEnd').value = settings.active_end || '23:00';
      if (document.getElementById('inputTargetGroup')) document.getElementById('inputTargetGroup').value = settings.target_group_url || '';
      if (document.getElementById('inputAutoLike')) document.getElementById('inputAutoLike').checked = (settings.auto_like_enabled === '1');
      
      // Cấu hình mở rộng mới
      if (document.getElementById('inputBlacklist')) document.getElementById('inputBlacklist').value = settings.blacklist_keywords || '';
      if (document.getElementById('inputBlockedAuthors')) document.getElementById('inputBlockedAuthors').value = settings.blocked_authors || 'chợ phim, to phim, tô phim, sofaflix, chophim, tophim, sofa flix, mâm phim, mamphim, vườn phim, vuonphim';
      if (document.getElementById('selectCommentMode')) document.getElementById('selectCommentMode').value = 'post';
      if (document.getElementById('selectMaxPostAge')) document.getElementById('selectMaxPostAge').value = settings.max_post_age_hours || '24';
      if (document.getElementById('inputFanpageRotation')) document.getElementById('inputFanpageRotation').value = settings.fanpage_rotation_list || 'Flex Phim';
      if (document.getElementById('selectRotateThreshold')) document.getElementById('selectRotateThreshold').value = settings.rotate_every_n_comments || '0';
      if (document.getElementById('selectInterval')) document.getElementById('selectInterval').value = settings.scan_interval || '10';
      if (document.getElementById('inputTelegramAlerts')) document.getElementById('inputTelegramAlerts').checked = (settings.telegram_alerts_enabled === '1');
      if (document.getElementById('inputThreadsTelegramAlerts')) document.getElementById('inputThreadsTelegramAlerts').checked = (settings.threads_telegram_alerts_enabled !== '0');
      updateThreadsTelegramUI(settings.threads_telegram_alerts_enabled !== '0');

      // Cấu hình Proxy và 4 vũ khí tối ưu
      if (document.getElementById('inputLinkCloak')) document.getElementById('inputLinkCloak').checked = (settings.link_cloaking_enabled === '1');
      if (document.getElementById('inputGeminiVision')) document.getElementById('inputGeminiVision').checked = (settings.gemini_vision_enabled !== '0');
      if (document.getElementById('inputWarmup')) document.getElementById('inputWarmup').checked = (settings.warmup_enabled === '1');
      if (document.getElementById('inputFallbackGeneral')) document.getElementById('inputFallbackGeneral').checked = (settings.fallback_to_general_posts === '1');

      // Cấu hình Threads
      if (document.getElementById('inputThreadsKeywords')) document.getElementById('inputThreadsKeywords').value = settings.threads_keywords || 'phim, review phim, web phim, netflix, cày phim, mọt phim, phim bộ';
      if (document.getElementById('selectThreadsInterval')) document.getElementById('selectThreadsInterval').value = settings.threads_scan_interval || '10';

      // Cấu hình X (Twitter)
      if (document.getElementById('inputXKeywords')) document.getElementById('inputXKeywords').value = settings.x_keywords || 'trend, drama, hot, showbiz, hóng, hài hước, meme, netflix, phim, anime, idol, bóng đá, việt nam';
      if (document.getElementById('selectXTargetMode')) document.getElementById('selectXTargetMode').value = settings.x_target_mode || 'viral';
      if (document.getElementById('selectXSearchType')) document.getElementById('selectXSearchType').value = settings.x_search_type || 'top';
      if (document.getElementById('selectXInterval')) document.getElementById('selectXInterval').value = settings.x_scan_interval || '2';
      if (document.getElementById('inputXDailyLimit')) document.getElementById('inputXDailyLimit').value = settings.x_daily_limit || '5';
      if (document.getElementById('inputXTelegramAlerts')) document.getElementById('inputXTelegramAlerts').checked = (settings.x_telegram_alerts_enabled !== '0');
      updateXTelegramUI(settings.x_telegram_alerts_enabled !== '0');

      // Cấu hình Anti-Ban X (Twitter)
      if (document.getElementById('inputXCheckpointProtect')) document.getElementById('inputXCheckpointProtect').checked = true;
      if (document.getElementById('inputXWarmup')) document.getElementById('inputXWarmup').checked = (settings.x_warmup_enabled !== '0');
      if (document.getElementById('inputXHumanDwell')) document.getElementById('inputXHumanDwell').checked = (settings.x_human_dwell_enabled !== '0');
      if (document.getElementById('inputXAntiDuplicate')) document.getElementById('inputXAntiDuplicate').checked = (settings.x_anti_duplicate_enabled !== '0');
      if (document.getElementById('inputXHourlyLimit')) document.getElementById('inputXHourlyLimit').value = settings.x_hourly_limit || '3';

      // Cấu hình thời gian cmt chạy nền (Delay Presets: 1, 2, 3, 5 phút)
      const fbPreset = settings.fb_delay_preset || '2';
      if (document.getElementById('selectFbDelayPreset')) document.getElementById('selectFbDelayPreset').value = fbPreset;
      if (document.getElementById('selectSettingsFbDelay')) document.getElementById('selectSettingsFbDelay').value = fbPreset;

      const threadsPreset = settings.threads_delay_preset || '2';
      if (document.getElementById('selectThreadsDelayPreset')) document.getElementById('selectThreadsDelayPreset').value = threadsPreset;
      if (document.getElementById('selectSettingsThreadsDelay')) document.getElementById('selectSettingsThreadsDelay').value = threadsPreset;

      const xPreset = settings.x_delay_preset || '2';
      if (document.getElementById('selectXDelayPreset')) document.getElementById('selectXDelayPreset').value = xPreset;
      if (document.getElementById('selectSettingsXDelay')) document.getElementById('selectSettingsXDelay').value = xPreset;

      // Update preview lines in newsfeed
      renderSpintaxPreview(settings.spintax_samples || '');

      // Tải danh sách Fanpage đã kết nối
      await loadFanpages();
    }
  } catch (err) {
    console.error("Lỗi tải cài đặt:", err);
  }
}

// ==================== QUẢN LÝ KẾT NỐI FANPAGE ====================
async function loadFanpages() {
  if (!window.pywebview || !window.pywebview.api) return;
  try {
    const res = await window.pywebview.api.get_fanpages_list();
    if (res) {
      const pages = res.pages || [];
      const selected = res.selected || (pages.length > 0 ? pages[0].page_name : "Flex Phim");
      const activePage = pages.find(page => page.page_name === selected);
      const readiness = document.getElementById('fbPageReadiness');
      if (readiness) readiness.textContent = activePage?.can_post
        ? `Page đang chọn: ${selected} · URL hợp lệ cho đăng bài và bình luận.`
        : 'Page đang chọn thiếu URL hợp lệ. Vào Tài khoản & Page để quét lại hoặc thêm Page với link đầy đủ.';

      // Cập nhật Dropdown chọn tài khoản trên Newsfeed
      const selectAccount = document.getElementById('selectAccount');
      if (selectAccount && pages.length > 0) {
        selectAccount.innerHTML = pages.map(p => `
          <option value="${escapeHtml(p.page_name)}" ${p.page_name === selected ? 'selected' : ''}>
            ${escapeHtml(p.page_name)} ${p.can_post ? '(Đã lưu)' : '(Thiếu link Page)'}
          </option>
        `).join('');
      }

      // Cập nhật Huy hiệu góc dưới bên trái
      const footerName = document.getElementById('footerPageName');
      if (footerName) {
        footerName.innerText = selected;
      }

      // Render danh sách Fanpage trong tab Tài khoản & Page
      const listContainer = document.getElementById('fanpagesListContainer');
      if (listContainer) {
        if (pages.length === 0) {
          listContainer.innerHTML = '<p class="text-xs text-slate-500 italic py-2">Chưa có Fanpage nào được thêm. Hãy bấm "Tự động quét" hoặc "Thêm Fanpage thủ công".</p>';
          return;
        }
        listContainer.innerHTML = pages.map(p => `
          <div class="bg-dark-input border ${p.page_name === selected ? 'border-brand-500 bg-brand-950/20' : 'border-dark-border'} p-3 rounded-lg flex items-center justify-between transition">
            <div class="flex items-center space-x-3">
              <div class="w-8 h-8 rounded-full ${p.page_name === selected ? 'bg-brand-600 text-white' : 'bg-zinc-800 text-slate-300'} flex items-center justify-center font-bold text-xs">
                ${escapeHtml(p.page_name.substring(0, 2).toUpperCase())}
              </div>
              <div>
                <p class="text-xs font-semibold text-slate-200">${escapeHtml(p.page_name)}</p>
                <p class="text-[11px] ${p.can_post ? 'text-slate-500' : 'text-amber-300'} truncate max-w-xs">${escapeHtml(p.can_post ? p.page_url : 'URL Page chưa hợp lệ · thêm lại Page')}</p>
              </div>
            </div>
            <div>
              ${p.page_name === selected ? 
                `<span class="px-2.5 py-1 text-[11px] font-semibold ${p.can_post ? 'bg-emerald-950 text-emerald-400 border-emerald-800' : 'bg-amber-950 text-amber-300 border-amber-800'} rounded-full border">${p.can_post ? '● Page đang chọn' : '● Cần sửa link Page'}</span>` :
                `<button onclick="selectActiveFanpage('${escapeHtml(p.page_name)}')" class="px-3 py-1 bg-[#252535] hover:bg-[#323245] text-slate-200 rounded text-xs border border-dark-border transition">Chọn trang này</button>`
              }
            </div>
          </div>
        `).join('');
      }
    }
  } catch (err) {
    console.error("Lỗi tải danh sách Fanpage:", err);
  }
}

async function selectActiveFanpage(name) {
  const selected = await window.pywebview.api.select_fanpage(name);
  if (!selected) return showToast('Page này thiếu URL hợp lệ; hãy thêm lại với link đầy đủ', true);
  showToast(`Đã chọn Fanpage "${name}" làm đại diện bình luận!`);
  loadFanpages();
}

async function onAccountDropdownChange(name) {
  const selected = await window.pywebview.api.select_fanpage(name);
  if (!selected) { loadFanpages(); return showToast('Page này thiếu URL hợp lệ; hãy thêm lại với link đầy đủ', true); }
  showToast(`Đã chuyển sang đại diện: ${name}`);
  loadFanpages();
}

async function scanFanpagesFromFB() {
  showToast("Đang mở trình duyệt quét danh sách Fanpage...");
  const res = await window.pywebview.api.scan_fanpages_from_facebook();
  if (res && res.success) {
    showToast(`Quét hoàn tất! Tìm thấy ${res.count} Fanpage.`);
    loadFanpages();
  } else {
    showToast("Không thể quét Fanpage. Hãy đảm bảo bạn đã đăng nhập Facebook trước.", true);
  }
}

async function addManualFanpage() {
  const name = prompt("Nhập Tên Fanpage của bạn (VD: Flex Phim):");
  if (!name || !name.trim()) return;
  const url = prompt("Nhập link đầy đủ của Fanpage (VD: https://www.facebook.com/tenpage hoặc profile.php?id=123):");
  if (!url) return;
  const res = await window.pywebview.api.add_fanpage(name.trim(), url.trim());
  if (res && res.success) {
    showToast(`Đã kết nối Fanpage: ${res.name}`);
    loadFanpages();
  } else {
    showToast("Lỗi: " + (res ? res.message : "Không thể thêm"), true);
  }
}

function renderSpintaxPreview(spintaxText) {
  const previewDiv = document.getElementById('spintaxPreviewLines');
  const lines = spintaxText.split('\n').filter(l => l.trim().length > 0);
  if (lines.length === 0) {
    previewDiv.innerHTML = '<span class="text-slate-500">Chưa thiết lập mẫu bình luận hoặc kịch bản AI.</span>';
    return;
  }
  previewDiv.innerHTML = lines.slice(0, 3).map(l => `<div class="truncate">${escapeHtml(l)}</div>`).join('');
}

function escapeHtml(str) {
  return String(str ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

// Test Gemini API Key
async function testGemini() {
  const geminiText = document.getElementById('geminiText');
  const geminiBadge = document.getElementById('geminiBadge');
  geminiText.innerText = 'Đang kiểm tra...';

  try {
    const key = document.getElementById('inputGeminiKey') ? document.getElementById('inputGeminiKey').value : '';
    const res = await window.pywebview.api.test_gemini(key);
    if (res.success) {
      geminiText.innerText = 'Gemini Đã kết nối';
      geminiBadge.classList.remove('text-amber-300');
      geminiBadge.classList.add('text-emerald-400');
      showToast("Kết nối Gemini AI thành công!");
    } else {
      geminiText.innerText = 'Gemini Lỗi: ' + res.message;
      geminiBadge.classList.remove('text-emerald-400');
      geminiBadge.classList.add('text-amber-300');
      showToast("Lỗi: " + res.message, true);
    }
  } catch (err) {
    geminiText.innerText = 'Lỗi kết nối';
    showToast("Không thể kiểm tra API", true);
  }
}

// Save Settings
async function saveAllSettings() {
  const payload = {
    min_delay: document.getElementById('inputMinDelay').value,
    max_delay: document.getElementById('inputMaxDelay').value,
    daily_limit: document.getElementById('inputDailyLimit').value,
    session_duration_minutes: document.getElementById('inputSessionDuration').value,
    active_start: document.getElementById('inputActiveStart').value,
    active_end: document.getElementById('inputActiveEnd').value,
    target_group_url: document.getElementById('inputTargetGroup') ? document.getElementById('inputTargetGroup').value : '',
    auto_like_enabled: (document.getElementById('inputAutoLike') && document.getElementById('inputAutoLike').checked) ? '1' : '0',
    telegram_alerts_enabled: (document.getElementById('inputTelegramAlerts') && document.getElementById('inputTelegramAlerts').checked) ? '1' : '0',
    threads_telegram_alerts_enabled: (document.getElementById('inputThreadsTelegramAlerts') && document.getElementById('inputThreadsTelegramAlerts').checked) ? '1' : '0',
    x_telegram_alerts_enabled: (document.getElementById('inputXTelegramAlerts') && document.getElementById('inputXTelegramAlerts').checked) ? '1' : '0',
    link_cloaking_enabled: (document.getElementById('inputLinkCloak') && document.getElementById('inputLinkCloak').checked) ? '1' : '0',
    gemini_vision_enabled: (document.getElementById('inputGeminiVision') && document.getElementById('inputGeminiVision').checked) ? '1' : '0',
    warmup_enabled: (document.getElementById('inputWarmup') && document.getElementById('inputWarmup').checked) ? '1' : '0',
    fallback_to_general_posts: (document.getElementById('inputFallbackGeneral') && document.getElementById('inputFallbackGeneral').checked) ? '1' : '0',
    blocked_authors: document.getElementById('inputBlockedAuthors') ? document.getElementById('inputBlockedAuthors').value : '',
    // Cấu hình Anti-Ban X
    x_checkpoint_protection: '1',
    x_warmup_enabled: (document.getElementById('inputXWarmup') && document.getElementById('inputXWarmup').checked) ? '1' : '0',
    x_human_dwell_enabled: (document.getElementById('inputXHumanDwell') && document.getElementById('inputXHumanDwell').checked) ? '1' : '0',
    x_anti_duplicate_enabled: (document.getElementById('inputXAntiDuplicate') && document.getElementById('inputXAntiDuplicate').checked) ? '1' : '0',
    x_hourly_limit: document.getElementById('inputXHourlyLimit') ? document.getElementById('inputXHourlyLimit').value : '15',
  };
  for (const [key, id] of Object.entries({gemini_api_key: 'inputGeminiKey', telegram_bot_token: 'inputTelegramToken', telegram_chat_id: 'inputTelegramChatId'})) {
    const value = document.getElementById(id)?.value.trim();
    if (value) payload[key] = value;
  }
  await window.pywebview.api.save_settings(payload);
  await loadConfig();
  showToast("Đã lưu cài đặt hệ thống & tối ưu!");
}

async function saveProxy() {
  const proxyStr = document.getElementById('inputProxy') ? document.getElementById('inputProxy').value.trim() : '';
  if (!proxyStr) {
    showToast("Nhập proxy mới; để trống sẽ giữ giá trị đã lưu", true);
    return;
  }
  await window.pywebview.api.set_setting("proxy_string", proxyStr);
  await loadConfig();
  showToast("Đã lưu Proxy!");
}

async function testProxy() {
  const proxyStr = document.getElementById('inputProxy') ? document.getElementById('inputProxy').value.trim() : '';
  showToast("Đang kiểm tra kết nối qua Proxy...");
  const res = await window.pywebview.api.test_proxy(proxyStr);
  if (res && res.success) {
    showToast(res.message);
  } else {
    showToast("Lỗi Proxy: " + (res ? res.message : "Không thể kết nối"), true);
  }
}

async function testTelegram() {
  const token = document.getElementById('inputTelegramToken') ? document.getElementById('inputTelegramToken').value.trim() : '';
  const chatId = document.getElementById('inputTelegramChatId') ? document.getElementById('inputTelegramChatId').value.trim() : '';
  showToast("Đang gửi tin nhắn test đến Telegram...");
  const res = await window.pywebview.api.test_telegram(token, chatId);
  if (res && res.success) {
    showToast("Gửi tin nhắn Telegram thành công! Hãy kiểm tra điện thoại.");
  } else {
    showToast("Lỗi gửi Telegram: " + (res ? res.message : "Không phản hồi"), true);
  }
}

async function clearSavedSecret(key, inputId) {
  const result = await window.pywebview.api.clear_secret(key);
  if (result.success) {
    document.getElementById(inputId).value = '';
    await loadConfig();
  }
  showToast(result.message, !result.success);
}

async function saveRotationSettings() {
  const payload = {
    fanpage_rotation_list: document.getElementById('inputFanpageRotation').value,
    rotate_every_n_comments: document.getElementById('selectRotateThreshold').value
  };
  await window.pywebview.api.save_settings(payload);
  showToast("Đã lưu cấu hình xoay vòng Fanpage!");
}

async function saveAISettings() {
  const payload = {
    topic: document.getElementById('inputTopic').value,
    persona: document.getElementById('inputPersona').value,
    brand_mention: document.getElementById('inputBrand').value,
    keywords: document.getElementById('inputKeywords').value,
    blacklist_keywords: document.getElementById('inputBlacklist') ? document.getElementById('inputBlacklist').value : '',
    blocked_authors: document.getElementById('inputBlockedAuthors') ? document.getElementById('inputBlockedAuthors').value : '',
    comment_mode: document.getElementById('selectCommentMode') ? document.getElementById('selectCommentMode').value : 'both',
    max_post_age_hours: document.getElementById('selectMaxPostAge') ? document.getElementById('selectMaxPostAge').value : '24',
    spintax_samples: document.getElementById('inputSpintax').value
  };
  await window.pywebview.api.save_settings(payload);
  renderSpintaxPreview(payload.spintax_samples);
  showToast("Đã lưu kịch bản AI thành công!");
}

// Actions
async function runScanOnly() {
  const result = await window.pywebview.api.scan_test();
  showToast(result.message, !result.success);
}

async function toggleAutoComment() {
  const result = await window.pywebview.api.start_auto();
  showToast(result.message, !result.success);
}

async function stopAutoComment() {
  showToast("Đang dừng tác vụ...");
  await window.pywebview.api.stop_auto();
}

async function openLoginBrowser() {
  showToast("Đang mở trình duyệt đăng nhập Facebook...");
  await window.pywebview.api.open_login_browser();
}

async function checkLoginStatus() {
  const indicator = document.getElementById('loginStatusIndicator');
  indicator.innerText = "Đang kiểm tra...";
  const res = await window.pywebview.api.check_login_status();
  const footerText = document.getElementById('footerLoginText');
  const footerDot = document.getElementById('footerLoginDot');
  if (res.is_logged_in) {
    indicator.innerHTML = '<span class="text-emerald-400 font-semibold">● Đã đăng nhập Facebook</span>';
    if (footerText) footerText.innerText = 'Đã đăng nhập Facebook';
    if (footerDot) footerDot.className = 'w-1.5 h-1.5 rounded-full bg-emerald-400 inline-block';
  } else {
    indicator.innerHTML = '<span class="text-amber-400 font-semibold">● Chưa đăng nhập. Hãy bấm mở trình duyệt để đăng nhập.</span>';
    if (footerText) footerText.innerText = 'Chưa đăng nhập Facebook';
    if (footerDot) footerDot.className = 'w-1.5 h-1.5 rounded-full bg-amber-400 inline-block';
  }
}

function updateInterval(val) {
  const minutes = Math.max(10, Number.parseInt(val, 10) || 10);
  window.pywebview.api.set_setting("scan_interval", String(minutes));
  showToast(`Đã đổi tần suất quét mỗi ${minutes} phút`);
}

function updateFeedSource(val) {
  window.pywebview.api.set_setting("feed_source", val);
  showToast(`Đã đổi nguồn bài viết: ${val}`);
}

async function openTargetUrlModal() {
  const input = prompt("Nhập link bài viết Facebook cần cmt (Nếu có nhiều link, có thể dán cách nhau bằng khoảng trắng hoặc xuống dòng):");
  if (input) {
    const urls = input.split(/[\s,]+/).filter(u => u.trim().startsWith("http"));
    if (urls.length > 0) {
      for (const u of urls) {
        await window.pywebview.api.add_target_url(u.trim());
      }
      showToast(`Đã thêm ${urls.length} bài viết vào danh sách cmt!`);
    } else {
      showToast("URL không hợp lệ (cần bắt đầu bằng https://...)", true);
    }
  }
}

async function exportLogsCSV() {
  showToast("Đang xuất lịch sử ra file Excel/CSV...");
  const res = await window.pywebview.api.export_csv();
  if (res && res.success) {
    showToast(`Xuất file thành công: ${res.path}`);
  } else {
    showToast("Không thể xuất file CSV", true);
  }
}

// Inspector & Details
function selectPostRow(index) {
  const post = currentLogs[index];
  if (!post) return;
  selectedPost = post;

  // Highlight selected row
  document.querySelectorAll('#logsTableBody tr').forEach((tr, i) => {
    if (i === index) {
      tr.classList.add('bg-brand-900/40', 'border-brand-500');
    } else {
      tr.classList.remove('bg-brand-900/40', 'border-brand-500');
    }
  });

  document.getElementById('selectedPostSnippet').innerText = post.post_snippet || post.content || 'Nội dung bài viết...';
  document.getElementById('selectedCommentText').value = post.comment_content || post.predicted_comment || '';
  updateReviewActions('facebook', post);
}

function updateReviewActions(platform, post) {
  const ids = {
    facebook: ['fbReviewActions', 'fbManualSendButton'],
    threads: ['threadsReviewActions', 'threadsManualSendButton'],
    x: ['xReviewActions', 'xManualSendButton']
  }[platform];
  const reviewPanel = document.getElementById(ids[0]);
  const sendButton = document.getElementById(ids[1]);
  const needsReview = post.status === 'Cần kiểm tra' && Number.isInteger(post.id);
  if (reviewPanel) reviewPanel.classList.toggle('hidden', !needsReview);
  if (sendButton) sendButton.disabled = needsReview || post.status === 'Đã gửi';
}

async function resolveSelectedReview(platform, wasSent) {
  const post = {facebook: selectedPost, threads: selectedThreadsPost, x: selectedXPost}[platform];
  if (!post || post.status !== 'Cần kiểm tra' || !Number.isInteger(post.id)) return;
  const result = await window.pywebview.api.resolve_review(platform, post.id, wasSent);
  if (!result.success) {
    showToast(result.message, true);
    return;
  }
  post.status = wasSent ? 'Đã gửi' : 'Lỗi';
  updateReviewActions(platform, post);
  showToast('Đã cập nhật kết quả kiểm tra thủ công.');
  if (platform === 'facebook') await pollBackendState();
  else if (platform === 'threads') await pollThreadsBackendState();
  else await pollXBackendState();
}

let commentImageEnabled = false;

function displayCommentImage(info) {
  commentImageEnabled = !!(info && info.enabled);
  const status = document.getElementById('commentImageStatus');
  const preview = document.getElementById('commentImagePreview');
  if (status) status.textContent = info && info.error ? info.error :
    (commentImageEnabled ? `Đang dùng ảnh: ${info.name}` : 'Chưa chọn ảnh.');
  if (preview) {
    preview.src = commentImageEnabled && info.preview ? info.preview : '';
    preview.classList.toggle('hidden', !preview.src);
  }
  document.querySelectorAll('.comment-image-active-status').forEach(el => {
    el.textContent = commentImageEnabled ? `Sẽ đính kèm ảnh: ${info.name}` : 'Bình luận bằng chữ.';
  });
  document.querySelectorAll('.comment-image-inline-preview').forEach(el => {
    el.src = commentImageEnabled && info.preview ? info.preview : '';
    el.classList.toggle('hidden', !el.src);
  });
}

async function loadCommentImageInfo() {
  try {
    displayCommentImage(await window.pywebview.api.get_comment_image_info());
  } catch (error) {
    showToast(`Không đọc được ảnh bình luận: ${error}`, true);
  }
}

async function uploadCommentImage(input) {
  const file = input.files && input.files[0];
  if (!file) return;
  if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type) || file.size > 8 * 1024 * 1024) {
    showToast('Chỉ nhận PNG, JPG hoặc WebP tối đa 8 MB', true);
    input.value = '';
    return;
  }
  try {
    const dataUrl = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = reject;
      reader.readAsDataURL(file);
    });
    const result = await window.pywebview.api.upload_comment_image(dataUrl);
    if (!result.success) throw new Error(result.message);
    displayCommentImage({...result, preview: dataUrl});
    showToast('Đã chọn ảnh cho bình luận thủ công và tự động');
  } catch (error) {
    showToast(`Không tải được ảnh: ${error}`, true);
  } finally {
    input.value = '';
  }
}

async function removeCommentImage() {
  await window.pywebview.api.remove_comment_image();
  displayCommentImage({enabled: false});
  document.getElementById('commentImageInput').value = '';
  showToast('Đã bỏ ảnh bình luận');
}

function openOriginalUrl() {
  if (selectedPost && selectedPost.post_url) {
    window.pywebview.api.open_url_external(selectedPost.post_url);
  } else {
    showToast("Vui lòng chọn 1 bài viết trước", true);
  }
}

async function sendManualComment() {
  if (!selectedPost || !selectedPost.post_url) {
    showToast("Chưa chọn bài viết để gửi", true);
    return;
  }
  const commentText = document.getElementById('selectedCommentText').value;
  if (!commentText.trim() && !commentImageEnabled) {
    showToast("Hãy nhập nội dung hoặc tải ảnh bình luận", true);
    return;
  }
  showToast("Đang gửi bình luận...");
  const res = await window.pywebview.api.send_manual_comment(selectedPost.post_url, commentText);
  if (res.success) {
    showToast("Bình luận thành công!");
  } else {
    showToast("Lỗi: " + res.message, true);
  }
}

// Polling State Updates from Python Backend
async function pollBackendState() {
  if (!window.pywebview || !window.pywebview.api) return;
  try {
    const state = await window.pywebview.api.get_state();
    if (state) {
      // Live Status
      if (document.getElementById('statusLiveText')) {
        document.getElementById('statusLiveText').innerText = state.live_status || 'Sẵn sàng hoạt động.';
      }

      // Countdown
      if (document.getElementById('countdownTimer')) {
        document.getElementById('countdownTimer').innerText = state.countdown || '';
      }

      // Auto comment state badge
      const autoPill = document.getElementById('autoStatusPill');
      const btnAutoToggle = document.getElementById('btnAutoToggle');
      const fbScanButton = document.getElementById('btnFbScanOnly');
      if (fbScanButton) {
        fbScanButton.disabled = !!state.scan_running || !!state.is_auto_running;
        fbScanButton.innerText = state.scan_running ? 'Đang quét thử...' : 'Quét thử - chưa gửi';
      }
      const sidebarFbBadge = document.getElementById('sidebarFbRunningBadge');
      if (state.is_auto_running) {
        autoPill.innerText = 'Đã bật';
        autoPill.className = 'px-2.5 py-1 rounded-full text-[11px] font-semibold bg-emerald-950 text-emerald-400 border border-emerald-800 animate-pulse';
        btnAutoToggle.innerText = facebookReviewRequired ? 'Đang quét & đề xuất...' : 'Đang tự bình luận...';
        btnAutoToggle.classList.add('opacity-75');
        if (sidebarFbBadge) sidebarFbBadge.classList.remove('hidden');
      } else {
        autoPill.innerText = 'Đang dừng';
        autoPill.className = 'px-2.5 py-1 rounded-full text-[11px] font-semibold bg-zinc-800 text-zinc-400 border border-zinc-700';
        btnAutoToggle.innerText = facebookReviewRequired ? 'Bật quét & đề xuất' : 'Bật tự bình luận';
        btnAutoToggle.classList.remove('opacity-75');
        if (sidebarFbBadge) sidebarFbBadge.classList.add('hidden');
      }

      // Render Logs Table
      if (state.logs && JSON.stringify(state.logs) !== JSON.stringify(currentLogs)) {
        currentLogs = state.logs;
        renderLogsTable(currentLogs);
      }

      // Update counters
      if (document.getElementById('totalCommentedBadge')) {
        document.getElementById('totalCommentedBadge').innerText = `${currentLogs.length} mục gần đây`;
      }
      if (document.getElementById('statTodayCount')) {
        document.getElementById('statTodayCount').innerText = state.today_count || '0';
      }
      renderOperationalStatus(state.operational_status);
    }
  } catch (err) {
    console.error("Lỗi polling state:", err);
  }
}

function renderLogsTable(logs) {
  const tbody = document.getElementById('logsTableBody');
  if (!tbody) return;

  if (logs.length === 0) {
    tbody.innerHTML = `
      <tr>
        <td colspan="3" class="py-6 text-center text-slate-500 italic">
          Chưa có bài viết nào được quét. Hãy bấm "Quét thử - chưa gửi" hoặc "Bật tự bình luận".
        </td>
      </tr>
    `;
    return;
  }

  tbody.innerHTML = logs.map((log, index) => {
    let statusClass = "bg-zinc-800 text-zinc-400 border-zinc-700";
    if (log.status === 'Đã gửi') {
      statusClass = "bg-emerald-950 text-emerald-400 border-emerald-800";
    } else if (log.status === 'Lỗi') {
      statusClass = "bg-red-950 text-red-400 border-red-800";
    } else if (log.status === 'Bỏ qua') {
      statusClass = "bg-slate-800 text-slate-300 border-slate-600";
    } else if (log.status === 'Cần kiểm tra' || log.status === 'Checkpoint') {
      statusClass = "bg-amber-950 text-amber-300 border-amber-700";
    } else if (log.status.includes('Quét thử')) {
      statusClass = "bg-amber-950 text-amber-300 border-amber-800";
    }

    return `
      <tr onclick="selectPostRow(${index})" class="hover:bg-dark-hover cursor-pointer transition border-b border-dark-border/40">
        <td class="py-2.5 px-3 max-w-[220px] truncate text-slate-300 font-medium">
          <div class="truncate">${escapeHtml(log.post_snippet || log.content || 'Bài viết Facebook')}</div>
          ${log.author || log.posted_at ? `<div class="truncate text-xs text-slate-500">${escapeHtml([log.author, log.posted_at].filter(Boolean).join(' · '))}</div>` : ''}
        </td>
        <td class="py-2.5 px-3 max-w-[260px] truncate text-slate-400 font-sans">
          ${escapeHtml(log.comment_content || log.predicted_comment || '')}
        </td>
        <td class="py-2.5 px-3 text-right">
          <span title="${escapeHtml(log.error_message || '')}" class="inline-block px-2 py-0.5 rounded-full text-[10px] font-semibold border ${statusClass}">
            ${escapeHtml(log.status)}
          </span>
          ${log.error_message ? `<div class="text-[10px] text-slate-500 truncate max-w-[150px]" title="${escapeHtml(log.error_message)}">${escapeHtml(log.error_message)}</div>` : ''}
        </td>
      </tr>
    `;
  }).join('');
}

// Window ready initialization
window.addEventListener('pywebviewready', () => {
  loadConfig();
  loadThreadsAccounts();
  loadCommentImageInfo();
  loadApprovalQueue();
  // Poll state every 1.5 seconds
  setInterval(() => {
    pollBackendState();
    pollThreadsBackendState();
    pollXBackendState();
  }, 1500);
  setInterval(() => { if (currentTab === 'queue') loadApprovalQueue(); }, 5000);
  setInterval(() => { if (currentTab === 'threads') loadThreadsAccounts(); }, 5000);
});

// ==================== THREADS AUTO BOT FUNCTIONS ====================
async function loadThreadsAccounts() {
  if (!window.pywebview?.api) return;
  const result = await window.pywebview.api.get_threads_accounts();
  threadsAccounts = result.accounts || [];
  const picker = document.getElementById('threadsAccountSelect');
  if (picker) {
    picker.innerHTML = threadsAccounts.map(account =>
      `<option value="${escapeHtml(account.id)}">${escapeHtml(account.label)}</option>`).join('');
    picker.value = result.selected;
  }
  const selectedAccount = threadsAccounts.find(account => account.id === result.selected);
  threadsReviewRequired = selectedAccount?.review_required !== false;
  const autoSend = document.getElementById('threadsAutoSendComments');
  if (autoSend) autoSend.checked = !threadsReviewRequired;
  const loginBadge = document.getElementById('threadsLoginStatusBadge');
  if (loginBadge && selectedAccount) {
    loginBadge.innerText = `${selectedAccount.label}: ${selectedAccount.checkpoint_hold ? 'cần xác minh' : selectedAccount.login_checked ? 'đã kiểm tra đăng nhập' : 'cần kiểm tra đăng nhập'}`;
    loginBadge.className = selectedAccount.checkpoint_hold ? 'text-amber-400 font-semibold' : selectedAccount.login_checked ? 'text-emerald-400 font-semibold' : 'text-slate-300 font-semibold';
  }
  const defaultPublisher = document.getElementById('btnThreadsPublishFilm');
  if (defaultPublisher) defaultPublisher.title = 'Dùng tài khoản Threads đang chọn và ảnh chụp PC/mobile từ FlexPhim';
  const status = document.getElementById('threadsAccountsStatus');
  if (status) status.innerHTML = threadsAccounts.map(account => {
    const state = account.checkpoint_hold ? 'Cần xác minh' : account.is_running ? 'Đang chạy' : account.scan_running ? 'Đang quét' : account.login_checked ? 'Đã đăng nhập' : 'Chưa kiểm tra đăng nhập';
    const color = account.checkpoint_hold ? 'text-amber-300 border-amber-700' : account.is_running ? 'text-emerald-300 border-emerald-700' : 'text-slate-300 border-dark-border';
    return `<span class="rounded-full border px-2 py-0.5 ${color}">${escapeHtml(account.label)} · ${state}</span>`;
  }).join('');
  const scheduleAccounts = document.getElementById('autoThreadsAccounts');
  if (scheduleAccounts) {
    const existing = [...scheduleAccounts.querySelectorAll('input:checked')].map(input => input.value);
    const saved = existing.length ? existing : (await window.pywebview.api.get_threads_state()).auto_hot_post.platforms || ['threads'];
    scheduleAccounts.innerHTML = '<strong>Threads đăng bài:</strong> ' + threadsAccounts.filter(account => account.enabled).map(account => {
      const key = account.id === 'default' ? 'threads' : `threads:${account.id}`;
      return `<label class="flex items-center gap-1 rounded border border-dark-border px-2 py-1"><input type="checkbox" value="${escapeHtml(key)}" ${saved.includes(key) ? 'checked' : ''}>${escapeHtml(account.label)}</label>`;
    }).join('');
  }
}

async function addThreadsAccount() {
  const input = document.getElementById('threadsAccountName');
  const result = await window.pywebview.api.add_threads_account(input.value.trim());
  showToast(result.message, !result.success);
  if (result.success) {
    input.value = '';
    await loadThreadsAccounts();
  }
}

async function selectThreadsAccount(id) {
  const result = await window.pywebview.api.select_threads_account(id);
  showToast(result.message, !result.success);
  await loadThreadsAccounts();
  await pollThreadsBackendState();
}

async function startAllThreadsAccounts() {
  const result = await window.pywebview.api.start_all_threads_auto();
  showToast(result.message, !result.success);
  await loadThreadsAccounts();
}

async function stopAllThreadsAccounts() {
  const result = await window.pywebview.api.stop_all_threads_auto();
  showToast(result.message, !result.success);
  await loadThreadsAccounts();
}

function saveThreadsKeywords(val) {
  if (window.pywebview && window.pywebview.api) {
    window.pywebview.api.set_setting("threads_keywords", val);
    showToast("Đã lưu từ khóa cào Threads!");
  }
}

function updateThreadsInterval(val) {
  if (window.pywebview && window.pywebview.api) {
    const minutes = Math.max(10, Number.parseInt(val, 10) || 10);
    window.pywebview.api.set_setting("threads_scan_interval", String(minutes));
    showToast(`Đã đổi tần suất cào Threads: ${minutes} phút`);
  }
}

async function openThreadsLoginBrowser() {
  const result = await window.pywebview.api.open_threads_login_browser();
  showToast(result.message, !result.success);
  if (result.success) await loadThreadsAccounts();
}

async function checkThreadsLoginStatus() {
  const badge = document.getElementById('threadsLoginStatusBadge');
  if (badge) badge.innerText = "Đang kiểm tra...";
  const res = await window.pywebview.api.check_threads_login_status();
  if (res && res.is_logged_in) {
    if (badge) {
      badge.innerText = "Trạng thái: Đã đăng nhập Threads";
      badge.className = "text-emerald-400 font-semibold";
    }
    showToast(res.message);
    await loadThreadsAccounts();
  } else {
    if (badge) {
      badge.innerText = "Trạng thái: Chưa đăng nhập Threads";
      badge.className = "text-amber-400 font-semibold";
    }
    showToast(res?.message || "Chưa đăng nhập Threads. Hãy bấm 'Đăng nhập Threads'.", true);
    await loadThreadsAccounts();
  }
}

async function toggleThreadsTelegram() {
  if (!window.pywebview || !window.pywebview.api) return;
  const res = await window.pywebview.api.toggle_threads_telegram_alerts();
  if (res && res.success) {
    updateThreadsTelegramUI(res.enabled);
    showToast(res.enabled ? "Đã bật báo Threads về Telegram!" : "Đã tắt báo Threads về Telegram!");
  }
}

async function testThreadsTelegram() {
  if (!window.pywebview || !window.pywebview.api) return;
  showToast("Đang gửi tin nhắn thử nghiệm Threads về Telegram...");
  const res = await window.pywebview.api.test_threads_telegram();
  if (res && res.success) {
    showToast("Gửi tin nhắn Telegram thành công! Hãy kiểm tra điện thoại.");
  } else {
    showToast("Lỗi gửi Telegram: " + (res ? res.message : "Chưa cấu hình Token/Chat ID"), true);
  }
}

function updateThreadsTelegramUI(enabled) {
  const text = document.getElementById('threadsTelegramStatusText');
  const dot = document.getElementById('threadsTelegramDot');
  const btn = document.getElementById('btnThreadsTelegramToggle');
  if (text) text.innerText = enabled ? "Báo Telegram: Bật" : "Báo Telegram: Tắt";
  if (dot) {
    dot.className = enabled ? "w-2 h-2 rounded-full bg-sky-400 animate-pulse" : "w-2 h-2 rounded-full bg-zinc-500";
  }
  if (btn) {
    if (enabled) {
      btn.className = "px-3 py-1.5 text-xs font-medium bg-[#132235] hover:bg-[#1a2f48] text-sky-400 border border-sky-600/40 rounded-md transition flex items-center space-x-1.5 shadow-sm";
    } else {
      btn.className = "px-3 py-1.5 text-xs font-medium bg-[#1e1e24] hover:bg-[#282832] text-slate-400 border border-dark-border rounded-md transition flex items-center space-x-1.5";
    }
  }
  if (document.getElementById('inputThreadsTelegramAlerts')) {
    document.getElementById('inputThreadsTelegramAlerts').checked = enabled;
  }
}

async function runThreadsScanOnly() {
  const result = await window.pywebview.api.scan_threads_test();
  showToast(result.message, !result.success);
}

async function publishThreadsFilmOnce() {
  const button = document.getElementById('btnThreadsPublishFilm');
  if (button) button.disabled = true;
  try {
    const result = await window.pywebview.api.publish_threads_from_flexphim();
    showToast(result.message || 'Không thể bắt đầu đăng bài', !result.success);
  } catch (err) {
    showToast('Không thể bắt đầu đăng bài Threads', true);
  } finally {
    if (button) button.disabled = false;
  }
}

async function publishHotFilmOnce() {
  const platforms = selectedHotPlatforms();
  if (!platforms.length) {
    showToast('Hãy chọn ít nhất một nền tảng', true);
    return;
  }
  const button = document.getElementById('btnHotFilmPublish');
  if (button) button.disabled = true;
  try {
    const result = await window.pywebview.api.start_hot_film_post(platforms);
    showToast(result.message || 'Không thể bắt đầu', !result.success);
  } catch (err) {
    showToast('Không thể bắt đầu đăng phim hot', true);
  } finally {
    if (button) button.disabled = false;
  }
}

async function previewFacebookPost() {
  const result = await window.pywebview.api.preview_hot_film_post(['facebook']);
  showToast(result.message || 'Không tạo được bản xem trước Facebook', !result.success);
  if (!result.success) return;
  document.getElementById('fbPostPreviewCaption').textContent = result.caption;
  document.getElementById('fbPostPreviewPc').src = result.pc_image;
  document.getElementById('fbPostPreviewMobile').src = result.mobile_image;
  document.getElementById('fbPostPreview').classList.remove('hidden');
}

async function publishFacebookPostOnce() {
  const result = await window.pywebview.api.start_hot_film_post(['facebook']);
  showToast(result.message || 'Không thể bắt đầu đăng Facebook', !result.success);
  await pollThreadsBackendState();
}

async function startFacebookPostSchedule() {
  const state = await window.pywebview.api.get_threads_state();
  const schedule = state.auto_hot_post || {};
  const platforms = schedule.enabled ? [...new Set([...(schedule.platforms || []), 'facebook'])] : ['facebook'];
  const time = schedule.enabled ? schedule.time : document.getElementById('fbAutoPostTime').value;
  const result = await window.pywebview.api.start_auto_hot_posts(platforms, time);
  showToast(result.message, !result.success);
  await pollThreadsBackendState();
}

async function stopFacebookPostSchedule() {
  const state = await window.pywebview.api.get_threads_state();
  const schedule = state.auto_hot_post || {};
  if (!schedule.enabled || !(schedule.platforms || []).includes('facebook')) return;
  const otherPlatforms = schedule.platforms.filter(platform => platform !== 'facebook');
  const result = otherPlatforms.length
    ? await window.pywebview.api.start_auto_hot_posts(otherPlatforms, schedule.time)
    : await window.pywebview.api.stop_auto_hot_posts();
  showToast(result.message, !result.success);
  await pollThreadsBackendState();
}

function selectedHotPlatforms() {
  const platforms = [
    ['hotPostFacebook', 'facebook'],
    ['hotPostX', 'x'],
  ].filter(([id]) => document.getElementById(id)?.checked).map(([, name]) => name);
  if (document.getElementById('hotPostThreads')?.checked) {
    const selected = document.getElementById('threadsAccountSelect')?.value || 'default';
    platforms.push(selected === 'default' ? 'threads' : `threads:${selected}`);
  }
  return platforms;
}

async function previewHotFilm() {
  const selected = document.getElementById('threadsAccountSelect')?.value || 'default';
  const platform = selected === 'default' ? 'threads' : `threads:${selected}`;
  const button = document.getElementById('btnHotFilmPreview');
  if (button) { button.disabled = true; button.innerText = 'Đang chụp phim hot...'; }
  try {
    const result = await window.pywebview.api.preview_hot_film_post([platform]);
    if (result.pc_image && result.mobile_image) {
      document.getElementById('hotFilmPreviewTitle').textContent = result.title || '';
      document.getElementById('hotFilmPreviewCaption').textContent = result.caption || 'Chưa tạo được caption giới thiệu web phim.';
      document.getElementById('hotFilmPreviewPc').src = result.pc_image;
      document.getElementById('hotFilmPreviewMobile').src = result.mobile_image;
      document.getElementById('hotFilmPreview').classList.remove('hidden');
    }
    showToast(result.message || 'Không chụp được phim', !result.success);
  } catch (error) {
    showToast('Không chụp được phim hot: ' + error, true);
  } finally {
    if (button) { button.disabled = false; button.innerText = 'Chụp thử PC/mobile · không đăng'; }
  }
}

async function startAutoHotPosts() {
  const platforms = [
    ['hotPostFacebook', 'facebook'], ['hotPostX', 'x'],
  ].filter(([id]) => document.getElementById(id)?.checked).map(([, name]) => name);
  if (document.getElementById('hotPostThreads')?.checked) {
    const selected = [...document.querySelectorAll('#autoThreadsAccounts input:checked')].map(input => input.value);
    if (!selected.length) return showToast('Hãy chọn ít nhất một tài khoản Threads hoặc bỏ tích Threads', true);
    platforms.push(...selected);
  }
  const time = document.getElementById('autoHotPostTime')?.value || '';
  const result = await window.pywebview.api.start_auto_hot_posts(platforms, time);
  showToast(result.message, !result.success);
  await pollThreadsBackendState();
}

async function stopAutoHotPosts() {
  const result = await window.pywebview.api.stop_auto_hot_posts();
  showToast(result.message, !result.success);
  await pollThreadsBackendState();
}

async function checkSelectedComposers() {
  const platforms = selectedHotPlatforms();
  if (!platforms.length) return showToast('Hãy chọn ít nhất một nền tảng', true);
  const result = await window.pywebview.api.start_composer_check(platforms);
  showToast(result.message, !result.success);
}

async function checkCommentComposer(platform) {
  const post = {facebook: selectedPost, threads: selectedThreadsPost, x: selectedXPost}[platform];
  if (!post || !post.post_url) return showToast('Hãy chọn một bài viết trước', true);
  const result = await window.pywebview.api.start_comment_composer_check(platform, post.post_url);
  showToast(result.message, !result.success);
}

let lastComposerCheckStatus = '';

async function resolveHotFilmPlatform(batchId, platform, wasSent) {
  const result = await window.pywebview.api.resolve_hot_film_post(batchId, platform, wasSent);
  showToast(result.message, !result.success);
  await pollThreadsBackendState();
}

async function resumeHotFilmBatch(batchId) {
  const result = await window.pywebview.api.resume_hot_film_post(batchId);
  showToast(result.message, !result.success);
  await pollThreadsBackendState();
}

function renderHotFilmBatches(rows, running) {
  const target = document.getElementById('hotFilmBatchList');
  if (!target) return;
  const groups = new Map();
  for (const row of rows || []) {
    if (!/^[a-f0-9]{32}$/.test(row.batch_id || '')) continue;
    if (!/^(facebook|threads|x|threads:[a-f0-9]{32})$/.test(row.platform)) continue;
    if (!groups.has(row.batch_id)) groups.set(row.batch_id, []);
    groups.get(row.batch_id).push(row);
  }
  target.innerHTML = [...groups.entries()].slice(0, 5).map(([batchId, entries]) => {
    const unresolved = entries.some(row => ['Đang gửi', 'Cần kiểm tra', 'Lỗi'].includes(row.status));
    const canResume = !running && !unresolved && entries.some(row => row.status === 'Chưa gửi');
    const statusRows = entries.map(row => {
      const account = row.platform.startsWith('threads:') ? threadsAccounts.find(item => item.id === row.platform.slice(8)) : null;
      const platform = account ? `Threads · ${account.label}` : ({facebook: 'Facebook', threads: 'Threads mặc định', x: 'X'}[row.platform] || row.platform);
      const review = ['Đang gửi', 'Cần kiểm tra', 'Lỗi'].includes(row.status) && !running;
      return `<div class="flex flex-wrap items-center gap-2 py-1 border-t border-dark-border/60">
        <span class="min-w-24 font-semibold text-slate-200">${escapeHtml(platform)}</span>
        <span class="text-slate-400">${escapeHtml(row.status)}</span>
        ${row.error_message ? `<span class="text-amber-300">${escapeHtml(row.error_message)}</span>` : ''}
        ${review ? `<button onclick="resolveHotFilmPlatform('${batchId}','${row.platform}',true)" class="rounded bg-[#3c604f] px-2 py-1">Đã đăng</button>
          <button onclick="resolveHotFilmPlatform('${batchId}','${row.platform}',false)" class="rounded bg-[#66483e] px-2 py-1">Chưa đăng</button>` : ''}
      </div>`;
    }).join('');
    return `<div class="rounded-lg border border-dark-border bg-dark-card p-3 space-y-1">
      <div class="flex items-center justify-between gap-2"><strong class="text-slate-100">${escapeHtml(entries[0].film_title)}</strong>
      ${canResume ? `<button onclick="resumeHotFilmBatch('${batchId}')" class="rounded bg-[#274054] px-3 py-1.5 text-white">Tiếp tục phần chưa gửi</button>` : ''}</div>
      <p class="text-slate-500">${escapeHtml(entries[0].caption)}</p>${statusRows}
    </div>`;
  }).join('');
}

async function toggleThreadsAutoComment() {
  const result = await window.pywebview.api.start_threads_auto();
  showToast(result.message, !result.success);
}

async function stopThreadsAutoComment() {
  showToast("Đang dừng Threads Auto Bot...");
  await window.pywebview.api.stop_threads_auto();
}

async function exportThreadsLogsCSV() {
  showToast("Đang xuất lịch sử Threads ra Excel/CSV...");
  const res = await window.pywebview.api.export_threads_csv();
  if (res && res.success) {
    showToast(`Xuất file thành công: ${res.path}`);
  } else {
    showToast("Không thể xuất file CSV Threads", true);
  }
}

function selectThreadsPostRow(index) {
  const post = currentThreadsLogs[index];
  if (!post) return;
  selectedThreadsPost = post;

  document.querySelectorAll('#threadsLogsTableBody tr').forEach((tr, i) => {
    if (i === index) {
      tr.classList.add('bg-pink-950/40', 'border-pink-500');
    } else {
      tr.classList.remove('bg-pink-950/40', 'border-pink-500');
    }
  });

  const snipEl = document.getElementById('selectedThreadsSnippet');
  if (snipEl) snipEl.innerText = post.post_snippet || post.content || 'Nội dung bài Threads...';

  const cmtEl = document.getElementById('selectedThreadsCommentText');
  if (cmtEl) cmtEl.value = post.comment_content || post.predicted_comment || '';
  updateReviewActions('threads', post);
}

function openOriginalThreadsUrl() {
  if (selectedThreadsPost && selectedThreadsPost.post_url) {
    window.pywebview.api.open_url_external(selectedThreadsPost.post_url);
  } else {
    showToast("Vui lòng chọn 1 bài Threads trước", true);
  }
}

async function sendThreadsManualComment() {
  if (!selectedThreadsPost || !selectedThreadsPost.post_url) {
    showToast("Chưa chọn bài Threads để gửi", true);
    return;
  }
  const commentText = document.getElementById('selectedThreadsCommentText').value;
  if (!commentText.trim() && !commentImageEnabled) {
    showToast("Hãy nhập nội dung hoặc tải ảnh bình luận", true);
    return;
  }
  showToast("Đang gửi bình luận vào Threads...");
  const res = await window.pywebview.api.send_threads_manual_comment(selectedThreadsPost.post_url, commentText);
  if (res && res.success) {
    showToast("Bình luận Threads thành công!");
  } else {
    showToast("Lỗi: " + (res ? res.message : "Không thể gửi"), true);
  }
}

async function pollThreadsBackendState() {
  if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.get_threads_state) return;
  try {
    const state = await window.pywebview.api.get_threads_state();
    if (state) {
      const threadsScanButton = document.getElementById('btnThreadsScanOnly');
      if (threadsScanButton) {
        threadsScanButton.disabled = !!state.scan_running || !!state.is_auto_running;
        threadsScanButton.innerText = state.scan_running ? 'Đang quét thử...' : 'Cào thử - chưa gửi';
      }
      const publishButton = document.getElementById('btnThreadsPublishFilm');
      if (publishButton) {
        publishButton.disabled = !!state.hot_publish_running || !!state.is_auto_running || !!state.checkpoint_hold;
        publishButton.innerText = state.hot_publish_running ? 'Đang chụp & đăng...' : 'Chụp phim & đăng Threads';
      }
      const publishInfo = document.getElementById('threadsPublishInfo');
      if (publishInfo) {
        const selected = document.getElementById('threadsAccountSelect')?.value || 'default';
        const platform = selected === 'default' ? 'threads' : `threads:${selected}`;
        const latest = (state.hot_published_posts || []).find(row => row.platform === platform);
        publishInfo.innerText = state.hot_publish_status || (latest
          ? `${latest.film_title}: ${latest.status}${latest.post_url ? ' · ' + latest.post_url : ''}${latest.error_message ? ' · ' + latest.error_message : ''}`
          : 'Tài khoản đang chọn sẽ dùng ảnh chụp PC/mobile và caption Gen Z nhẹ giới thiệu web phim, không ghi tên hay link. Bấm “Chụp thử” để xem trước mà không đăng.');
      }
      const hotButton = document.getElementById('btnHotFilmPublish');
      if (hotButton) {
        hotButton.disabled = !!state.hot_publish_running || !!state.composer_check_running;
        hotButton.innerText = state.hot_publish_running ? 'Đang xử lý phim hot...' : 'Chọn phim hot & đăng 1 lượt';
      }
      const composerButton = document.getElementById('btnComposerCheck');
      if (composerButton) composerButton.disabled = !!state.hot_publish_running || !!state.composer_check_running;
      const composerInfo = document.getElementById('composerCheckInfo');
      if (composerInfo) composerInfo.innerText = state.composer_check_status || '';
      if (state.composer_check_status !== lastComposerCheckStatus) {
        lastComposerCheckStatus = state.composer_check_status || '';
        if (!state.composer_check_running && lastComposerCheckStatus) showToast(lastComposerCheckStatus);
      }
      const hotInfo = document.getElementById('hotFilmPublishInfo');
      if (hotInfo) {
        const latestHot = (state.hot_published_posts || [])[0];
        hotInfo.innerText = state.hot_publish_status || (latestHot
          ? `${latestHot.film_title} · ${latestHot.platform} · ${latestHot.status}${latestHot.error_message ? ' · ' + latestHot.error_message : ''}`
          : 'Chưa có lượt đăng phim hot.');
      }
      const schedule = state.auto_hot_post || {};
      const fbScheduleTime = document.getElementById('fbAutoPostTime');
      if (fbScheduleTime && !fbScheduleTime.dataset.loaded && schedule.time) {
        fbScheduleTime.value = schedule.time;
        fbScheduleTime.dataset.loaded = '1';
      }
      const fbPostStatus = document.getElementById('fbPostStatus');
      if (fbPostStatus) {
        const latestFb = (state.hot_published_posts || []).find(row => row.platform === 'facebook');
        const fbScheduled = !!schedule.enabled && (schedule.platforms || []).includes('facebook');
        fbPostStatus.textContent = (fbScheduled ? `Đã hẹn đăng Facebook lúc ${schedule.time}, ngày tiếp theo ${schedule.next_date}.` : 'Lịch Facebook đang tắt.')
          + (state.hot_publish_running ? ' Đang xử lý lượt đăng...' : '')
          + (latestFb ? ` Bài gần nhất: ${latestFb.film_title} · ${latestFb.status}${latestFb.error_message ? ' · ' + latestFb.error_message : ''}` : '')
          + ((schedule.blocked || []).includes('facebook') ? ' Facebook đang cần xác minh đăng nhập.' : '');
      }
      const scheduleInfo = document.getElementById('autoHotPostInfo');
      const scheduleTime = document.getElementById('autoHotPostTime');
      if (scheduleTime && !scheduleTime.dataset.loaded && schedule.time) {
        scheduleTime.value = schedule.time;
        scheduleTime.dataset.loaded = '1';
      }
      if (scheduleInfo) {
        const latest = (schedule.runs || [])[0];
        scheduleInfo.innerText = (schedule.enabled ? `Đã hẹn ${schedule.next_date || 'chưa xác định'} lúc ${schedule.time}; chưa đăng ngay · ${(schedule.platforms || []).join(', ')}` : 'Lịch tự đăng đang tắt.')
          + ((schedule.blocked || []).length ? ` · CẦN XÁC MINH: ${schedule.blocked.join(', ')}; lịch không thể đăng khi còn bị giữ` : '')
          + (schedule.message ? ` · ${schedule.message}` : '')
          + (latest ? ` · Lượt ${latest.run_date}: ${latest.status}${latest.batch_id ? ' · mã ' + latest.batch_id : ''}` : '');
      }
      const scheduleStart = document.getElementById('btnAutoHotPostStart');
      const scheduleStop = document.getElementById('btnAutoHotPostStop');
      if (scheduleStart) scheduleStart.disabled = !!schedule.enabled || !!schedule.running;
      if (scheduleStop) scheduleStop.disabled = !schedule.enabled;
      renderHotFilmBatches(state.hot_published_posts, state.hot_publish_running);
      if (document.getElementById('threadsStatusLiveText')) {
        document.getElementById('threadsStatusLiveText').innerText = state.live_status || 'Sẵn sàng cào bài và bình luận Threads.';
      }
      if (document.getElementById('threadsCountdownTimer')) {
        document.getElementById('threadsCountdownTimer').innerText = state.countdown || '';
      }

      const autoPill = document.getElementById('threadsAutoStatusPill');
      const btnToggle = document.getElementById('btnThreadsAutoToggle');
      const sidebarThreadsBadge = document.getElementById('sidebarThreadsRunningBadge');
      if (state.is_auto_running) {
        if (autoPill) {
          autoPill.innerText = 'Đang tự cào & cmt';
          autoPill.className = 'px-2.5 py-1 rounded-full text-[11px] font-semibold bg-pink-950 text-pink-300 border border-pink-800 animate-pulse';
        }
        if (btnToggle) {
          btnToggle.innerText = 'Đang chạy tự động...';
          btnToggle.classList.add('opacity-75');
        }
        if (sidebarThreadsBadge) sidebarThreadsBadge.classList.remove('hidden');
      } else {
        if (autoPill) {
          autoPill.innerText = 'Đang dừng';
          autoPill.className = 'px-2.5 py-1 rounded-full text-[11px] font-semibold bg-zinc-800 text-zinc-400 border border-zinc-700';
        }
        if (btnToggle) {
          btnToggle.innerText = threadsReviewRequired ? 'Bật quét & đề xuất' : 'Bật tự cào & bình luận';
          btnToggle.classList.remove('opacity-75');
        }
        if (sidebarThreadsBadge) sidebarThreadsBadge.classList.add('hidden');
      }

      if (state.logs && JSON.stringify(state.logs) !== JSON.stringify(currentThreadsLogs)) {
        currentThreadsLogs = state.logs;
        renderThreadsLogsTable(currentThreadsLogs);
      }

      if (document.getElementById('threadsTotalCommentedBadge')) {
        document.getElementById('threadsTotalCommentedBadge').innerText = `${currentThreadsLogs.length} mục gần đây`;
      }
    }
  } catch (err) {
    console.error("Lỗi polling Threads state:", err);
  }
}

function renderThreadsLogsTable(logs) {
  const tbody = document.getElementById('threadsLogsTableBody');
  if (!tbody) return;

  if (logs.length === 0) {
    tbody.innerHTML = `
      <tr>
        <td colspan="3" class="py-6 text-center text-slate-500 italic">
          Chưa có bài Threads nào được quét. Hãy bấm "Cào thử - chưa gửi" hoặc "Bật tự cào & bình luận".
        </td>
      </tr>
    `;
    return;
  }

  tbody.innerHTML = logs.map((log, index) => {
    let statusClass = "bg-zinc-800 text-zinc-400 border-zinc-700";
    if (log.status === 'Đã gửi') {
      statusClass = "bg-emerald-950 text-emerald-400 border-emerald-800";
    } else if (log.status === 'Lỗi') {
      statusClass = "bg-red-950 text-red-400 border-red-800";
    } else if (log.status === 'Bỏ qua') {
      statusClass = "bg-slate-800 text-slate-300 border-slate-600";
    } else if (log.status === 'Cần kiểm tra' || log.status === 'Checkpoint') {
      statusClass = "bg-amber-950 text-amber-300 border-amber-700";
    } else if (log.status.includes('Quét thử') || log.status.includes('Cào thử')) {
      statusClass = "bg-amber-950 text-amber-300 border-amber-800";
    }

    return `
      <tr onclick="selectThreadsPostRow(${index})" class="hover:bg-dark-hover cursor-pointer transition border-b border-dark-border/40">
        <td class="py-2.5 px-3 max-w-[220px] truncate text-slate-300 font-medium">
          <div class="truncate">${escapeHtml(log.post_snippet || log.content || 'Bài viết Threads')}</div>
          ${log.author || log.posted_at ? `<div class="truncate text-xs text-slate-500">${escapeHtml([log.author, log.posted_at].filter(Boolean).join(' · '))}</div>` : ''}
        </td>
        <td class="py-2.5 px-3 max-w-[260px] truncate text-slate-400 font-sans">
          ${escapeHtml(log.comment_content || log.predicted_comment || '')}
        </td>
        <td class="py-2.5 px-3 text-right">
          <span title="${escapeHtml(log.error_message || '')}" class="inline-block px-2 py-0.5 rounded-full text-[10px] font-semibold border ${statusClass}">
            ${escapeHtml(log.status)}
          </span>
          ${log.error_message ? `<div class="text-[10px] text-slate-500 truncate max-w-[150px]" title="${escapeHtml(log.error_message)}">${escapeHtml(log.error_message)}</div>` : ''}
        </td>
      </tr>
    `;
  }).join('');
}

// ==================== CÀI ĐẶT THỜI GIAN CMT CHẠY NỀN (1p, 2p, 3p, 5p) ====================
async function updateFbDelayPreset(val) {
  let minSec = 110, maxSec = 130;
  if (val === "1") { minSec = 50; maxSec = 70; }
  else if (val === "2") { minSec = 110; maxSec = 130; }
  else if (val === "3") { minSec = 170; maxSec = 190; }
  else if (val === "5") { minSec = 280; maxSec = 320; }

  if (document.getElementById('selectFbDelayPreset')) document.getElementById('selectFbDelayPreset').value = val;
  if (document.getElementById('selectSettingsFbDelay')) document.getElementById('selectSettingsFbDelay').value = val;
  if (document.getElementById('inputMinDelay')) document.getElementById('inputMinDelay').value = minSec;
  if (document.getElementById('inputMaxDelay')) document.getElementById('inputMaxDelay').value = maxSec;

  if (window.pywebview && window.pywebview.api) {
    await window.pywebview.api.save_settings({
      fb_delay_preset: val,
      min_delay: String(minSec),
      max_delay: String(maxSec)
    });
    showToast(`Đã chỉnh thời gian cmt FB chạy nền: ${val} phút (giãn cách ~${minSec}-${maxSec}s)`);
  }
}

function onSettingsFbDelayChange(val) {
  updateFbDelayPreset(val);
}

async function updateThreadsDelayPreset(val) {
  let minSec = 110, maxSec = 130;
  if (val === "1") { minSec = 50; maxSec = 70; }
  else if (val === "2") { minSec = 110; maxSec = 130; }
  else if (val === "3") { minSec = 170; maxSec = 190; }
  else if (val === "5") { minSec = 280; maxSec = 320; }

  if (document.getElementById('selectThreadsDelayPreset')) document.getElementById('selectThreadsDelayPreset').value = val;
  if (document.getElementById('selectSettingsThreadsDelay')) document.getElementById('selectSettingsThreadsDelay').value = val;

  if (window.pywebview && window.pywebview.api) {
    await window.pywebview.api.save_settings({
      threads_delay_preset: val,
      threads_min_delay: String(minSec),
      threads_max_delay: String(maxSec)
    });
    showToast(`Đã chỉnh thời gian cmt Threads chạy nền: ${val} phút (giãn cách ~${minSec}-${maxSec}s)`);
  }
}

function onSettingsThreadsDelayChange(val) {
  updateThreadsDelayPreset(val);
}

// ==================== 𝕏 (TWITTER) AUTO BOT FUNCTIONS ====================
function saveXKeywords(val) {
  if (window.pywebview && window.pywebview.api) {
    window.pywebview.api.set_setting("x_keywords", val);
    showToast("Đã lưu từ khóa cào 𝕏 (Twitter)!");
  }
}

function updateXInterval(val) {
  if (window.pywebview && window.pywebview.api) {
    window.pywebview.api.set_setting("x_scan_interval", val);
    showToast(`Đã đổi tần suất cào 𝕏: ${val} phút`);
  }
}

function saveXDailyLimit(val) {
  if (window.pywebview && window.pywebview.api) {
    const limit = Math.max(1, Math.min(250, Number.parseInt(val, 10) || 5));
    document.getElementById('inputXDailyLimit').value = String(limit);
    window.pywebview.api.set_setting("x_daily_limit", String(limit));
    showToast(`Đã đổi giới hạn cmt 𝕏: ${limit} bài/ngày!`);
  }
}

function setXKeywordsPreset(type) {
  let kw = "";
  if (type === 'viral') {
    kw = "trend, drama, hot, showbiz, hóng, hài hước, meme, netflix, phim, phim rạp, anime, idol, bóng đá, việt nam";
    if (document.getElementById('selectXTargetMode')) {
      document.getElementById('selectXTargetMode').value = 'viral';
      updateXTargetMode('viral');
    }
  } else if (type === 'hot') {
    kw = "phim rạp, phim hay, bom tấn, review phim, spoil phim, chiếu rạp, rạp chiếu phim, vé xem phim";
  } else if (type === 'netflix') {
    kw = "netflix, cày phim, web phim, mọt phim, phim bộ, xem phim tối, phim hot";
  } else if (type === '18') {
    kw = "phim 18+, cảnh nóng, phim người lớn, tâm lý 18+, phim cấp 3, không che, phim chiếu rạp 18+";
  } else if (type === 'anime') {
    kw = "anime vietsub, kdrama, phim hàn, phim hoa ngữ, hoạt hình, wibu, cày anime";
  }
  if (kw && document.getElementById('inputXKeywords')) {
    document.getElementById('inputXKeywords').value = kw;
    saveXKeywords(kw);
    showToast("Đã nạp bộ từ khóa bắt trend mới!");
  }
}

function updateXTargetMode(val) {
  if (window.pywebview && window.pywebview.api) {
    window.pywebview.api.set_setting("x_target_mode", val);
    showToast(val === "viral" ? "Đã chuyển: Đón Trend Nhiều View (Mọi chủ đề)!" : "Đã chuyển: Chỉ cào bài Phim ảnh!");
  }
}

function updateXSearchType(val) {
  if (window.pywebview && window.pywebview.api) {
    window.pywebview.api.set_setting("x_search_type", val);
    showToast(val === "top" ? "Đã chuyển nguồn: Top Thịnh Hành (Nhiều view nhất)!" : "Đã chuyển nguồn: Mới nhất (Vừa đăng)!");
  }
}

async function openXLoginBrowser() {
  showToast("Đang mở trình duyệt riêng biệt đăng nhập 𝕏...");
  await window.pywebview.api.open_x_login_browser();
}

async function checkXLoginStatus() {
  const badge = document.getElementById('xLoginStatusBadge');
  if (badge) badge.innerText = "Đang kiểm tra...";
  const res = await window.pywebview.api.check_x_login_status();
  if (res && res.is_logged_in) {
    if (badge) {
      badge.innerText = "Trạng thái: Đã đăng nhập 𝕏";
      badge.className = "text-emerald-400 font-semibold";
    }
    showToast("Tài khoản 𝕏 đã sẵn sàng!");
  } else {
    if (badge) {
      badge.innerText = "Trạng thái: Chưa đăng nhập 𝕏";
      badge.className = "text-amber-400 font-semibold";
    }
    showToast("Chưa đăng nhập 𝕏. Hãy bấm 'Đăng nhập 𝕏'.", true);
  }
}

async function toggleXTelegram() {
  if (!window.pywebview || !window.pywebview.api) return;
  const res = await window.pywebview.api.toggle_x_telegram_alerts();
  if (res && res.success) {
    updateXTelegramUI(res.enabled);
    showToast(res.enabled ? "Đã bật báo 𝕏 về Telegram!" : "Đã tắt báo 𝕏 về Telegram!");
  }
}

async function testXTelegram() {
  if (!window.pywebview || !window.pywebview.api) return;
  showToast("Đang gửi tin nhắn thử nghiệm 𝕏 về Telegram...");
  const res = await window.pywebview.api.test_x_telegram();
  if (res && res.success) {
    showToast("Gửi tin nhắn Telegram thành công! Hãy kiểm tra điện thoại.");
  } else {
    showToast("Lỗi gửi Telegram: " + (res ? res.message : "Chưa cấu hình Token/Chat ID"), true);
  }
}

function updateXTelegramUI(enabled) {
  const text = document.getElementById('xTelegramStatusText');
  const dot = document.getElementById('xTelegramDot');
  const btn = document.getElementById('btnXTelegramToggle');
  if (text) text.innerText = enabled ? "Báo Telegram: Bật" : "Báo Telegram: Tắt";
  if (dot) {
    dot.className = enabled ? "w-2 h-2 rounded-full bg-sky-400 animate-pulse" : "w-2 h-2 rounded-full bg-zinc-500";
  }
  if (btn) {
    if (enabled) {
      btn.className = "px-3 py-1.5 text-xs font-medium bg-[#132235] hover:bg-[#1a2f48] text-sky-400 border border-sky-600/40 rounded-md transition flex items-center space-x-1.5 shadow-sm";
    } else {
      btn.className = "px-3 py-1.5 text-xs font-medium bg-[#1e1e24] hover:bg-[#282832] text-slate-400 border border-dark-border rounded-md transition flex items-center space-x-1.5";
    }
  }
  if (document.getElementById('inputXTelegramAlerts')) {
    document.getElementById('inputXTelegramAlerts').checked = enabled;
  }
}

async function runXScanOnly() {
  const result = await window.pywebview.api.scan_x_test();
  showToast(result.message, !result.success);
}

async function toggleXAutoComment() {
  const result = await window.pywebview.api.start_x_auto();
  showToast(result.message, !result.success);
}

async function stopXAutoComment() {
  showToast("Đang dừng 𝕏 Auto Bot...");
  await window.pywebview.api.stop_x_auto();
}

async function exportXLogsCSV() {
  showToast("Đang xuất lịch sử 𝕏 ra Excel/CSV...");
  const res = await window.pywebview.api.export_x_csv();
  if (res && res.success) {
    showToast(`Xuất file thành công: ${res.path}`);
  } else {
    showToast("Không thể xuất file CSV 𝕏", true);
  }
}

function selectXPostRow(index) {
  const post = currentXLogs[index];
  if (!post) return;
  selectedXPost = post;

  document.querySelectorAll('#xLogsTableBody tr').forEach((tr, i) => {
    if (i === index) {
      tr.classList.add('bg-sky-950/40', 'border-sky-500');
    } else {
      tr.classList.remove('bg-sky-950/40', 'border-sky-500');
    }
  });

  const snipEl = document.getElementById('selectedXSnippet');
  if (snipEl) snipEl.innerText = post.post_snippet || post.content || 'Nội dung Tweet...';

  const cmtEl = document.getElementById('selectedXCommentText');
  if (cmtEl) cmtEl.value = post.comment_content || post.predicted_comment || '';
  updateReviewActions('x', post);
}

function openOriginalXUrl() {
  if (selectedXPost && selectedXPost.post_url) {
    window.pywebview.api.open_url_external(selectedXPost.post_url);
  } else {
    showToast("Vui lòng chọn 1 Tweet trước", true);
  }
}

async function sendXManualComment() {
  if (!selectedXPost || !selectedXPost.post_url) {
    showToast("Chưa chọn Tweet để gửi", true);
    return;
  }
  const commentText = document.getElementById('selectedXCommentText').value;
  if (!commentText.trim() && !commentImageEnabled) {
    showToast("Hãy nhập nội dung hoặc tải ảnh bình luận", true);
    return;
  }
  showToast("Đang gửi bình luận vào 𝕏...");
  const res = await window.pywebview.api.send_x_manual_comment(selectedXPost.post_url, commentText);
  if (res && res.success) {
    showToast("Bình luận 𝕏 thành công!");
  } else {
    showToast("Lỗi: " + (res ? res.message : "Không thể gửi"), true);
  }
}

async function pollXBackendState() {
  if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.get_x_state) return;
  try {
    const state = await window.pywebview.api.get_x_state();
    if (state) {
      if (document.getElementById('xStatusLiveText')) {
        document.getElementById('xStatusLiveText').innerText = state.live_status || 'Sẵn sàng cào tweet và bình luận 𝕏.';
      }
      if (document.getElementById('xCountdownTimer')) {
        document.getElementById('xCountdownTimer').innerText = state.countdown || '';
      }

      const autoPill = document.getElementById('xAutoStatusPill');
      const btnToggle = document.getElementById('btnXAutoToggle');
      const sidebarXBadge = document.getElementById('sidebarXRunningBadge');
      if (state.is_auto_running) {
        if (autoPill) {
          autoPill.innerText = 'Đang tự cào & cmt';
          autoPill.className = 'px-2.5 py-1 rounded-full text-[11px] font-semibold bg-sky-950 text-sky-300 border border-sky-800 animate-pulse';
        }
        if (btnToggle) {
          btnToggle.innerText = 'Đang chạy tự động...';
          btnToggle.classList.add('opacity-75');
        }
        if (sidebarXBadge) sidebarXBadge.classList.remove('hidden');
      } else {
        if (autoPill) {
          autoPill.innerText = 'Đang dừng';
          autoPill.className = 'px-2.5 py-1 rounded-full text-[11px] font-semibold bg-zinc-800 text-zinc-400 border border-zinc-700';
        }
        if (btnToggle) {
          btnToggle.innerText = reviewRequired ? 'Bật quét & đề xuất' : 'Bật tự cào & bình luận';
          btnToggle.classList.remove('opacity-75');
        }
        if (sidebarXBadge) sidebarXBadge.classList.add('hidden');
      }

      if (state.logs && JSON.stringify(state.logs) !== JSON.stringify(currentXLogs)) {
        currentXLogs = state.logs;
        renderXLogsTable(currentXLogs);
      }

      if (document.getElementById('xTotalCommentedBadge')) {
        document.getElementById('xTotalCommentedBadge').innerText = `${currentXLogs.length} mục gần đây`;
      }
    }
  } catch (err) {
    console.error("Lỗi polling 𝕏 state:", err);
  }
}

function renderXLogsTable(logs) {
  const tbody = document.getElementById('xLogsTableBody');
  if (!tbody) return;

  if (logs.length === 0) {
    tbody.innerHTML = `
      <tr>
        <td colspan="3" class="py-6 text-center text-slate-500 italic">
          Chưa có tweet 𝕏 nào được quét. Hãy bấm "Cào thử - chưa gửi" hoặc "Bật tự cào & bình luận".
        </td>
      </tr>
    `;
    return;
  }

  tbody.innerHTML = logs.map((log, index) => {
    let statusClass = "bg-zinc-800 text-zinc-400 border-zinc-700";
    if (log.status === 'Đã gửi') {
      statusClass = "bg-emerald-950 text-emerald-400 border-emerald-800";
    } else if (log.status === 'Lỗi') {
      statusClass = "bg-red-950 text-red-400 border-red-800";
    } else if (log.status === 'Bỏ qua') {
      statusClass = "bg-slate-800 text-slate-300 border-slate-600";
    } else if (log.status === 'Cần kiểm tra' || log.status === 'Checkpoint') {
      statusClass = "bg-amber-950 text-amber-300 border-amber-700";
    } else if (log.status.includes('Quét thử') || log.status.includes('Cào thử')) {
      statusClass = "bg-amber-950 text-amber-300 border-amber-800";
    }

    return `
      <tr onclick="selectXPostRow(${index})" class="hover:bg-dark-hover cursor-pointer transition border-b border-dark-border/40">
        <td class="py-2.5 px-3 max-w-[220px] truncate text-slate-300 font-medium">
          <div class="truncate">${escapeHtml(log.post_snippet || log.content || 'Tweet 𝕏')}</div>
          ${log.author || log.posted_at ? `<div class="truncate text-xs text-slate-500">${escapeHtml([log.author, log.posted_at].filter(Boolean).join(' · '))}</div>` : ''}
        </td>
        <td class="py-2.5 px-3 max-w-[260px] truncate text-slate-400 font-sans">
          ${escapeHtml(log.comment_content || log.predicted_comment || '')}
        </td>
        <td class="py-2.5 px-3 text-right">
          <span title="${escapeHtml(log.error_message || '')}" class="inline-block px-2 py-0.5 rounded-full text-[10px] font-semibold border ${statusClass}">
            ${escapeHtml(log.status)}
          </span>
          ${log.error_message ? `<div class="text-[10px] text-slate-500 truncate max-w-[150px]" title="${escapeHtml(log.error_message)}">${escapeHtml(log.error_message)}</div>` : ''}
        </td>
      </tr>
    `;
  }).join('');
}

// ==================== CÀI ĐẶT THỜI GIAN CMT 𝕏 CHẠY NỀN (30s, 1p, 2p, 3p, 5p) ====================
async function updateXDelayPreset(val) {
  let minSec = 110, maxSec = 130;
  if (val === "0.5") { minSec = 25; maxSec = 35; }
  else if (val === "1") { minSec = 50; maxSec = 70; }
  else if (val === "2") { minSec = 110; maxSec = 130; }
  else if (val === "3") { minSec = 170; maxSec = 190; }
  else if (val === "5") { minSec = 280; maxSec = 320; }

  if (document.getElementById('selectXDelayPreset')) document.getElementById('selectXDelayPreset').value = val;
  if (document.getElementById('selectSettingsXDelay')) document.getElementById('selectSettingsXDelay').value = val;

  if (window.pywebview && window.pywebview.api) {
    await window.pywebview.api.save_settings({
      x_delay_preset: val,
      x_min_delay: String(minSec),
      x_max_delay: String(maxSec)
    });
    showToast(`Đã chỉnh thời gian cmt 𝕏 chạy nền: ${val} phút (giãn cách ~${minSec}-${maxSec}s)`);
  }
}

function onSettingsXDelayChange(val) {
  updateXDelayPreset(val);
}

