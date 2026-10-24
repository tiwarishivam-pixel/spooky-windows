// hellospooky: the hero demo (Spooky explaining an equation by drawing on it)
// and a note for visitors who aren't on Windows.

(function showNoteForOtherDevices() {
  const isWindows = /Windows/i.test(navigator.userAgent);
  if (isWindows) {
    return;
  }
  document.querySelectorAll(".other-device-note").forEach((note) => {
    note.hidden = false;
  });
})();

(function playExplanationDemo() {
  const canvas = document.querySelector(".demo-canvas");
  if (!canvas) {
    return;
  }

  const buddy = document.getElementById("buddy");
  const inkLayer = canvas.querySelector(".ink");
  const regionTint = canvas.querySelector(".ink-tint");
  const regionReveal = document.getElementById("region-reveal-path");
  const slopeRing = document.getElementById("ring-slope");
  const interceptRing = document.getElementById("ring-intercept");
  const interceptArrow = document.getElementById("arrow-intercept");
  const arrowHead = document.getElementById("arrow-head");
  const slopePill = document.getElementById("pill-slope");
  const interceptPill = document.getElementById("pill-intercept");
  const userCaption = document.querySelector(".caption-user");
  const spookyCaptions = [...document.querySelectorAll(".caption-spooky")];

  // Where the buddy rests: beside the mouse pointer, as in the app.
  const restingPosition = { x: 583, y: 387 };
  // The triangle's tip relative to its centre, so the tip (not the middle) touches the ink.
  const tipOffset = { x: 5.2, y: -7.4 };
  let buddyPosition = { ...restingPosition };

  slopeRing.setAttribute("d", handDrawnRing(146, 153, 30, 29, 7));
  interceptRing.setAttribute("d", handDrawnRing(256, 153, 18, 28, 11));
  const drawablePaths = [regionReveal, slopeRing, interceptRing, interceptArrow, arrowHead];

  const prefersReducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (prefersReducedMotion) {
    showFinishedExplanation();
    return;
  }

  let isDemoOnScreen = true;
  new IntersectionObserver((entries) => {
    isDemoOnScreen = entries[0].isIntersecting;
  }).observe(canvas);

  runForever();

  async function runForever() {
    while (true) {
      while (!isDemoOnScreen || document.hidden) {
        await sleep(400);
      }
      await playOnce();
    }
  }

  async function playOnce() {
    resetMarks();
    showCaption(userCaption);
    await sleep(2100);

    showCaption(spookyCaptions[0]);
    await flyTo(pathStart(regionReveal), 650);
    regionTint.classList.add("is-visible");
    await drawWithPen(regionReveal, 1200);
    await sleep(1200);

    showCaption(spookyCaptions[1]);
    await flyTo(pathStart(slopeRing), 550);
    await drawWithPen(slopeRing, 750);
    await flyTo({ x: 146, y: 102 }, 300);
    slopePill.classList.add("is-visible");
    await sleep(2300);

    showCaption(spookyCaptions[2]);
    await flyTo(pathStart(interceptRing), 550);
    await drawWithPen(interceptRing, 600);
    await flyTo(pathStart(interceptArrow), 250);
    await drawWithPen(interceptArrow, 650);
    await drawWithPen(arrowHead, 200);
    interceptPill.classList.add("is-visible");
    await sleep(2600);

    // Spooky stops talking, so its marks clear, as they do in the app.
    showCaption(null);
    inkLayer.classList.add("is-clearing");
    await flyTo(restingPosition, 700);
    await sleep(900);
  }

  function resetMarks() {
    inkLayer.classList.remove("is-clearing");
    regionTint.classList.remove("is-visible");
    slopePill.classList.remove("is-visible");
    interceptPill.classList.remove("is-visible");
    drawablePaths.forEach((path) => setDrawnFraction(path, 0));
  }

  function showFinishedExplanation() {
    drawablePaths.forEach((path) => setDrawnFraction(path, 1));
    regionTint.classList.add("is-visible");
    slopePill.classList.add("is-visible");
    interceptPill.classList.add("is-visible");
    showCaption(spookyCaptions[2]);
    moveBuddyTipTo({ x: 410, y: 234 });
  }

  function showCaption(captionToShow) {
    [userCaption, ...spookyCaptions].forEach((caption) => {
      caption.classList.toggle("is-visible", caption === captionToShow);
    });
  }

  function setDrawnFraction(path, fraction) {
    const length = path.getTotalLength();
    path.style.strokeDasharray = `${length}`;
    path.style.strokeDashoffset = `${length * (1 - fraction)}`;
  }

  function pathStart(path) {
    const point = path.getPointAtLength(0);
    return { x: point.x, y: point.y };
  }

  // The buddy holds the pen: it rides the tip of each stroke as it is drawn.
  async function drawWithPen(path, durationMilliseconds) {
    const length = path.getTotalLength();
    await tween(durationMilliseconds, (progress) => {
      setDrawnFraction(path, progress);
      const point = path.getPointAtLength(length * progress);
      moveBuddyTipTo({ x: point.x, y: point.y });
    });
  }

  // Flies in a gentle arc, like the buddy's flight in the app.
  async function flyTo(target, durationMilliseconds) {
    const start = { ...buddyPosition };
    const tipTarget = { x: target.x - tipOffset.x, y: target.y - tipOffset.y };
    const control = {
      x: (start.x + tipTarget.x) / 2,
      y: Math.min(start.y, tipTarget.y) - Math.min(80, Math.hypot(tipTarget.x - start.x, tipTarget.y - start.y) * 0.25),
    };
    await tween(durationMilliseconds, (linearProgress) => {
      const progress = easeInOut(linearProgress);
      const inverse = 1 - progress;
      setBuddyPosition({
        x: inverse * inverse * start.x + 2 * inverse * progress * control.x + progress * progress * tipTarget.x,
        y: inverse * inverse * start.y + 2 * inverse * progress * control.y + progress * progress * tipTarget.y,
      });
    });
  }

  function moveBuddyTipTo(point) {
    setBuddyPosition({ x: point.x - tipOffset.x, y: point.y - tipOffset.y });
  }

  function setBuddyPosition(position) {
    buddyPosition = position;
    buddy.setAttribute("transform", `translate(${position.x.toFixed(1)} ${position.y.toFixed(1)})`);
  }
})();

// A ring that goes a little past where it started and wobbles slightly, like a pen.
function handDrawnRing(centerX, centerY, radiusX, radiusY, seed) {
  let randomState = seed;
  const random = () => {
    randomState = (randomState * 9301 + 49297) % 233280;
    return randomState / 233280;
  };
  const startAngle = (205 + random() * 30) * (Math.PI / 180);
  const sweep = Math.PI * 2 * 1.08;
  const drift = (random() - 0.5) * 0.06;
  const wavePhase = random() * Math.PI * 2;
  const pointCount = 72;
  const points = [];
  for (let index = 0; index <= pointCount; index += 1) {
    const progress = index / pointCount;
    const angle = startAngle + sweep * progress;
    const wobble = 1 + drift * progress + 0.018 * Math.sin(wavePhase + progress * 9);
    points.push(`${(centerX + radiusX * wobble * Math.cos(angle)).toFixed(1)} ${(centerY + radiusY * wobble * Math.sin(angle)).toFixed(1)}`);
  }
  return `M${points.join(" L")}`;
}

function tween(durationMilliseconds, onFrame) {
  return new Promise((resolve) => {
    const startTime = performance.now();
    function frame(now) {
      const progress = Math.min(1, (now - startTime) / durationMilliseconds);
      onFrame(progress);
      if (progress < 1) {
        requestAnimationFrame(frame);
      } else {
        resolve();
      }
    }
    requestAnimationFrame(frame);
  });
}

function easeInOut(progress) {
  return progress < 0.5 ? 4 * progress * progress * progress : 1 - Math.pow(-2 * progress + 2, 3) / 2;
}

function sleep(milliseconds) {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}
