const revealObserver = new IntersectionObserver(
  (entries) => {
    entries.forEach((entry) => {
      if (entry.isIntersecting) {
        entry.target.classList.add("is-visible");
        revealObserver.unobserve(entry.target);
      }
    });
  },
  { threshold: 0.14 }
);

document.querySelectorAll(".reveal").forEach((element) => {
  revealObserver.observe(element);
});

const storySteps = [...document.querySelectorAll(".story-step")];
const screenPanels = [...document.querySelectorAll(".screen-panel")];
const progressDots = [...document.querySelectorAll(".visual-progress span")];

function activateStoryStep(index) {
  storySteps.forEach((step, stepIndex) => {
    step.classList.toggle("is-active", stepIndex === index);
  });
  screenPanels.forEach((panel, panelIndex) => {
    panel.classList.toggle("is-active", panelIndex === index);
  });
  progressDots.forEach((dot, dotIndex) => {
    dot.classList.toggle("is-active", dotIndex === index);
  });
}

const storyObserver = new IntersectionObserver(
  (entries) => {
    const visibleEntries = entries
      .filter((entry) => entry.isIntersecting)
      .sort((a, b) => b.intersectionRatio - a.intersectionRatio);

    if (visibleEntries.length > 0) {
      activateStoryStep(Number(visibleEntries[0].target.dataset.step));
    }
  },
  {
    rootMargin: "-30% 0px -42% 0px",
    threshold: [0, 0.25, 0.5, 0.75]
  }
);

storySteps.forEach((step) => storyObserver.observe(step));

const journey = document.querySelector(".file-journey");
let animationFrame = null;

function updateScrollEffects() {
  if (journey && window.innerWidth > 700) {
    const heroProgress = Math.min(window.scrollY / Math.max(window.innerHeight, 1), 1);
    journey.style.transform = `translateY(${heroProgress * 22}px) scale(${1 - heroProgress * 0.025})`;
  } else if (journey) {
    journey.style.transform = "";
  }

  animationFrame = null;
}

function requestScrollUpdate() {
  if (animationFrame === null) {
    animationFrame = requestAnimationFrame(updateScrollEffects);
  }
}

window.addEventListener("scroll", requestScrollUpdate, { passive: true });
window.addEventListener("resize", requestScrollUpdate);
updateScrollEffects();

document.querySelectorAll(".edit-details").forEach((details) => {
  details.addEventListener("toggle", () => {
    if (details.open) {
      window.setTimeout(() => {
        details.scrollIntoView({ behavior: "smooth", block: "center" });
      }, 120);
    }
  });
});

const SUPPORT_EMAIL = "dlwhdghk1259@naver.com";
const supportDevice = /Android/i.test(navigator.userAgent) ? "Android"
  : /iPad/i.test(navigator.userAgent) || (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1) ? "iPad"
  : /iPhone|iPod/i.test(navigator.userAgent) ? "iPhone"
  : /Windows/i.test(navigator.userAgent) ? "Windows" : "잘 모르겠음";
const supportDeviceSelect = document.getElementById("support-os");
if (supportDeviceSelect) supportDeviceSelect.value = supportDevice;

function getSupportFormValue(id, fallback = "작성하지 않음") {
  const value = document.getElementById(id)?.value.trim();
  return value || fallback;
}

function buildSupportMessage() {
  const pagePlatform = (
    (supportDevice !== "잘 모르겠음" ? supportDevice : null) ||
    navigator.userAgentData?.platform ||
    navigator.platform ||
    "확인할 수 없음"
  );
  const browser = (navigator.userAgent.match(/(?:EdgiOS|EdgA|Edg|SamsungBrowser)\/[\d.]+/) ||
    navigator.userAgent.match(/(?:CriOS|FxiOS|Chrome|Firefox|Version)\/[\d.]+/))?.[0] || "확인 필요";

  return [
    "[멘토 엑셀일지 도우미 오류 문의]",
    "",
    `받는 사람: ${SUPPORT_EMAIL}`,
    "메일 제목: [멘토 엑셀일지 도우미] 오류 문의",
    "",
    "1. 사용한 기기",
    getSupportFormValue("support-os"),
    "",
    "2. 문제가 생긴 화면",
    getSupportFormValue("support-stage"),
    "",
    "3. 문제가 생기기 직전에 누른 버튼",
    getSupportFormValue("support-action"),
    "",
    "4. 화면에서 일어난 일",
    getSupportFormValue("support-problem"),
    "",
    "5. 화면에 나온 오류 문구",
    getSupportFormValue("support-error"),
    "",
    "6. 엑셀 파일이 만들어졌나요?",
    "예 / 아니요 중 하나를 남겨주세요.",
    "",
    "7. 첨부 확인",
    "가능하면 오류 화면 캡처와 화면의 '오류 내용 복사'로 복사한 내용을 함께 보내주세요.",
    "",
    "[자동으로 포함된 정보]",
    `기기 정보: ${pagePlatform}`,
    `브라우저: ${browser}`,
    `서비스 주소: ${location.origin}`,
    "이용 방식: 웹 도우미",
    "",
    "※ 이름·생년월일·1365 아이디·멘티 정보는 보내지 마세요. 캡처에서는 가리고 원본 일지·사진은 첨부하지 마세요."
  ].join("\n");
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const helper = document.createElement("textarea");
    helper.value = text;
    helper.setAttribute("readonly", "");
    helper.style.position = "fixed";
    helper.style.opacity = "0";
    document.body.appendChild(helper);
    helper.select();
    try {
      return document.execCommand("copy");
    } catch {
      return false;
    } finally {
      helper.remove();
    }
  }
}

const supportForm = document.getElementById("support-form");
const supportStatus = document.getElementById("support-status");
const supportFallback = document.getElementById("support-copy-fallback");

function showManualCopy(text, copied) {
  supportFallback.hidden = copied;
  supportFallback.value = copied ? "" : text;
  if (!copied) { supportFallback.focus(); supportFallback.select(); }
}

document.getElementById("copy-support-email")?.addEventListener("click", async () => {
  const copied = await copyText(SUPPORT_EMAIL);
  showManualCopy(SUPPORT_EMAIL, copied);
  supportStatus.textContent = copied
    ? "받는 메일 주소가 복사되었습니다."
    : `주소를 복사하지 못했습니다: ${SUPPORT_EMAIL}`;
});

supportForm?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const problemField = document.getElementById("support-problem");
  if (!problemField?.value.trim()) {
    problemField?.focus();
    supportStatus.textContent = "화면에서 일어난 일을 먼저 적어주세요.";
    return;
  }

  const message = buildSupportMessage();
  const copied = await copyText(message);
  showManualCopy(message, copied);
  supportStatus.textContent = copied
    ? "문의 내용이 복사되었습니다. 평소 사용하는 메일을 열어 붙여넣어주세요."
    : "자동 복사를 하지 못했습니다. 아래 문의 내용을 선택해 직접 복사해주세요.";
});

window.addEventListener("DOMContentLoaded", () => {
  if (window.lucide) {
    window.lucide.createIcons();
  }
});
