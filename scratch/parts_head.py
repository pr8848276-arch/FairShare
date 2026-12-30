# Head, CSS, and CDNs
HEAD_HTML = r"""<!DOCTYPE html>
<html lang="en" class="h-full">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
  <title>FairShare — Smart Shared Expense Splitter, OCR & UPI Settlement</title>

  <!-- Google Fonts: Plus Jakarta Sans -->
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@300;400;500;600;700;800&display=swap" rel="stylesheet">

  <!-- Tailwind CSS CDN -->
  <script src="https://cdn.tailwindcss.com"></script>
  <script>
    tailwind.config = {
      darkMode: 'class',
      theme: {
        extend: {
          fontFamily: {
            sans: ['"Plus Jakarta Sans"', 'system-ui', 'sans-serif'],
          },
          colors: {
            brand: {
              50: '#eef2ff',
              100: '#e0e7ff',
              200: '#c7d2fe',
              300: '#a5b4fc',
              400: '#818cf8',
              500: '#6366f1',
              600: '#4f46e5',
              700: '#4338ca',
              800: '#3730a3',
              900: '#312e81',
            }
          }
        }
      }
    }
  </script>

  <!-- Firebase Compat SDKs (official order: app -> auth -> firestore) -->
  <script src="https://www.gstatic.com/firebasejs/10.8.0/firebase-app-compat.js"></script>
  <script src="https://www.gstatic.com/firebasejs/10.8.0/firebase-auth-compat.js"></script>
  <script src="https://www.gstatic.com/firebasejs/10.8.0/firebase-firestore-compat.js"></script>

  <!-- External Firebase Web Config (HTTP-referrer-restricted; see firebase-config.example.js) -->
  <script src="firebase-config.js" onerror="/* external firebase-config.js not present */"></script>

  <!-- QR Code Generator CDN -->
  <script src="https://cdnjs.cloudflare.com/ajax/libs/qrcodejs/1.0.0/qrcode.min.js"></script>

  <!-- Chart.js for Visual Analytics CDN -->
  <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>

  <!-- Tesseract.js for AI Client-side OCR Scanner CDN -->
  <script src="https://cdn.jsdelivr.net/npm/tesseract.js@5/dist/tesseract.min.js"></script>

  <style>
    /* Custom scrollbars */
    ::-webkit-scrollbar {
      width: 6px;
      height: 6px;
    }
    ::-webkit-scrollbar-track {
      background: rgba(0, 0, 0, 0.04);
    }
    .dark ::-webkit-scrollbar-track {
      background: rgba(255, 255, 255, 0.04);
    }
    ::-webkit-scrollbar-thumb {
      background: rgba(99, 102, 241, 0.25);
      border-radius: 9999px;
    }
    ::-webkit-scrollbar-thumb:hover {
      background: rgba(99, 102, 241, 0.45);
    }
    @keyframes pulse-subtle {
      0%, 100% { opacity: 1; transform: scale(1); }
      50% { opacity: 0.65; transform: scale(1.08); }
    }
    .pulse-subtle {
      animation: pulse-subtle 2.5s ease-in-out infinite;
    }
    @keyframes scan-laser {
      0% { top: 0%; opacity: 0.8; }
      50% { top: 95%; opacity: 1; }
      100% { top: 0%; opacity: 0.8; }
    }
    .scan-laser-line {
      animation: scan-laser 2s ease-in-out infinite;
    }
    /* Safe touch highlight */
    * {
      -webkit-tap-highlight-color: transparent;
    }
    .tab-active {
      border-color: #6366f1;
      color: #4f46e5;
      font-weight: 700;
    }
    .dark .tab-active {
      border-color: #818cf8;
      color: #a5b4fc;
    }

    /* ==========================================================================
       MODERN 3D GLASSMORPHIC & SOFT-3D (NEUMORPHIC + ELEVATED DEPTH) THEME
       ========================================================================== */
    :root {
      --bg-mesh-light:
        radial-gradient(at 10% 8%, rgba(99, 102, 241, 0.16) 0px, transparent 48%),
        radial-gradient(at 92% 12%, rgba(168, 85, 247, 0.14) 0px, transparent 45%),
        radial-gradient(at 78% 88%, rgba(20, 184, 166, 0.12) 0px, transparent 48%),
        radial-gradient(at 16% 85%, rgba(236, 72, 153, 0.08) 0px, transparent 42%),
        linear-gradient(145deg, #f3f6fc 0%, #eaeef9 50%, #f5f7fd 100%);
      --bg-mesh-dark:
        radial-gradient(at 12% 10%, rgba(99, 102, 241, 0.22) 0px, transparent 48%),
        radial-gradient(at 88% 15%, rgba(168, 85, 247, 0.18) 0px, transparent 46%),
        radial-gradient(at 76% 86%, rgba(16, 185, 129, 0.13) 0px, transparent 46%),
        linear-gradient(155deg, #070b18 0%, #0d1326 52%, #090e1d 100%);
      --card-shadow-light:
        0 18px 36px -14px rgba(30, 41, 82, 0.14),
        0 8px 16px -8px rgba(79, 70, 229, 0.10),
        0 2px 4px rgba(15, 23, 42, 0.04),
        inset 0 1px 0 rgba(255, 255, 255, 0.92),
        inset 0 -1px 0 rgba(148, 163, 184, 0.16);
      --card-shadow-hover-light:
        0 26px 46px -16px rgba(30, 41, 82, 0.20),
        0 12px 22px -10px rgba(79, 70, 229, 0.16),
        inset 0 1px 0 rgba(255, 255, 255, 1),
        inset 0 -1px 0 rgba(99, 102, 241, 0.14);
      --card-shadow-dark:
        0 22px 42px -14px rgba(0, 0, 0, 0.65),
        0 10px 20px -10px rgba(79, 70, 229, 0.22),
        0 1px 2px rgba(0, 0, 0, 0.4),
        inset 0 1px 0 rgba(255, 255, 255, 0.10),
        inset 0 -1px 0 rgba(0, 0, 0, 0.45);
      --card-shadow-hover-dark:
        0 28px 52px -14px rgba(0, 0, 0, 0.78),
        0 14px 28px -10px rgba(99, 102, 241, 0.30),
        inset 0 1px 0 rgba(255, 255, 255, 0.15),
        inset 0 -1px 0 rgba(99, 102, 241, 0.18);
    }

    body {
      background: var(--bg-mesh-light) !important;
      background-attachment: fixed !important;
      perspective: 1400px;
    }

    .dark body {
      background: var(--bg-mesh-dark) !important;
      background-attachment: fixed !important;
    }

    /* Elevated 3D Header */
    .header-3d {
      background: rgba(255, 255, 255, 0.78) !important;
      backdrop-filter: blur(18px) saturate(150%);
      -webkit-backdrop-filter: blur(18px) saturate(150%);
      border-bottom: 1px solid rgba(255, 255, 255, 0.85) !important;
      box-shadow:
        0 10px 30px -12px rgba(30, 41, 82, 0.14),
        0 1px 0 rgba(148, 163, 184, 0.18),
        inset 0 1px 0 rgba(255, 255, 255, 0.9);
    }
    .dark .header-3d {
      background: rgba(11, 17, 34, 0.78) !important;
      border-bottom: 1px solid rgba(148, 163, 184, 0.12) !important;
      box-shadow:
        0 14px 34px -12px rgba(0, 0, 0, 0.65),
        inset 0 1px 0 rgba(255, 255, 255, 0.06);
    }

    /* Glassmorphic Soft-3D Floating Cards */
    .card-3d {
      background: linear-gradient(145deg, rgba(255, 255, 255, 0.88), rgba(244, 247, 255, 0.78)) !important;
      backdrop-filter: blur(14px) saturate(140%);
      -webkit-backdrop-filter: blur(14px) saturate(140%);
      border: 1px solid rgba(255, 255, 255, 0.9) !important;
      box-shadow: var(--card-shadow-light) !important;
      transform: translateZ(0);
      transition: transform 0.24s cubic-bezier(0.22, 1, 0.36, 1), box-shadow 0.24s cubic-bezier(0.22, 1, 0.36, 1), border-color 0.24s ease;
    }
    .card-3d:hover {
      transform: translateY(-3px) translateZ(6px);
      box-shadow: var(--card-shadow-hover-light) !important;
      border-color: rgba(129, 140, 248, 0.38) !important;
    }
    .dark .card-3d {
      background: linear-gradient(145deg, rgba(22, 31, 56, 0.86), rgba(13, 19, 38, 0.84)) !important;
      border: 1px solid rgba(148, 163, 184, 0.15) !important;
      box-shadow: var(--card-shadow-dark) !important;
    }
    .dark .card-3d:hover {
      box-shadow: var(--card-shadow-hover-dark) !important;
      border-color: rgba(129, 140, 248, 0.32) !important;
    }

    /* Hero 3D Perspective Card (Settlement, Analytics & Recurring Banners) */
    .card-3d-hero {
      box-shadow:
        0 26px 52px -18px rgba(49, 46, 129, 0.48),
        0 10px 24px -10px rgba(15, 23, 42, 0.35),
        inset 0 1px 0 rgba(255, 255, 255, 0.22),
        inset 0 -2px 0 rgba(0, 0, 0, 0.24) !important;
      border: 1px solid rgba(165, 180, 252, 0.28) !important;
      transform: translateZ(0);
      transition: transform 0.28s cubic-bezier(0.22, 1, 0.36, 1), box-shadow 0.28s ease;
    }
    .card-3d-hero:hover {
      transform: perspective(1200px) rotateX(0.6deg) translateY(-3px);
      box-shadow:
        0 34px 64px -20px rgba(49, 46, 129, 0.56),
        0 14px 28px -10px rgba(15, 23, 42, 0.4),
        inset 0 1px 0 rgba(255, 255, 255, 0.3),
        inset 0 -2px 0 rgba(0, 0, 0, 0.28) !important;
    }

    /* 3D Modal Shell */
    .card-3d-modal {
      background: linear-gradient(155deg, rgba(255, 255, 255, 0.96), rgba(241, 245, 255, 0.92)) !important;
      backdrop-filter: blur(22px) saturate(160%);
      -webkit-backdrop-filter: blur(22px) saturate(160%);
      border: 1px solid rgba(255, 255, 255, 0.95) !important;
      box-shadow:
        0 35px 75px -18px rgba(15, 23, 42, 0.34),
        0 16px 32px -12px rgba(79, 70, 229, 0.22),
        inset 0 1px 1px rgba(255, 255, 255, 1),
        inset 0 -2px 0 rgba(148, 163, 184, 0.22) !important;
    }
    .dark .card-3d-modal {
      background: linear-gradient(155deg, rgba(21, 30, 54, 0.95), rgba(11, 16, 32, 0.96)) !important;
      border: 1px solid rgba(148, 163, 184, 0.18) !important;
      box-shadow:
        0 38px 80px -18px rgba(0, 0, 0, 0.85),
        0 18px 36px -12px rgba(79, 70, 229, 0.28),
        inset 0 1px 1px rgba(255, 255, 255, 0.12),
        inset 0 -2px 0 rgba(0, 0, 0, 0.5) !important;
    }

    /* Ambient 3D Auth Backdrop */
    .auth-backdrop-3d {
      background:
        radial-gradient(circle at 18% 22%, rgba(99, 102, 241, 0.40) 0%, transparent 45%),
        radial-gradient(circle at 82% 78%, rgba(168, 85, 247, 0.35) 0%, transparent 46%),
        radial-gradient(circle at 50% 50%, rgba(15, 23, 42, 0.78) 0%, rgba(7, 11, 24, 0.92) 100%) !important;
      backdrop-filter: blur(18px) saturate(135%) !important;
      -webkit-backdrop-filter: blur(18px) saturate(135%) !important;
    }

    /* Subtle Recessed 3D Inputs & Well Displays */
    input:not([type="checkbox"]):not([type="radio"]),
    select,
    textarea,
    .calc-screen-3d {
      box-shadow:
        inset 0 2px 5px rgba(15, 23, 42, 0.08),
        inset 0 -1px 0 rgba(255, 255, 255, 0.85),
        0 1px 0 rgba(255, 255, 255, 0.65);
      transition: box-shadow 0.18s ease, border-color 0.18s ease, transform 0.15s ease;
    }
    .dark input:not([type="checkbox"]):not([type="radio"]),
    .dark select,
    .dark textarea,
    .dark .calc-screen-3d {
      box-shadow:
        inset 0 2px 6px rgba(0, 0, 0, 0.50),
        inset 0 -1px 0 rgba(255, 255, 255, 0.05);
    }

    /* Global Tactile 3D Raised Buttons */
    button:not(:disabled) {
      transform: translateY(0);
      transition: transform 0.14s cubic-bezier(0.22, 1, 0.36, 1), box-shadow 0.14s cubic-bezier(0.22, 1, 0.36, 1), background-color 0.18s ease, border-color 0.18s ease;
    }
    button:not(:disabled):hover {
      transform: translateY(-2px);
    }
    button:not(:disabled):active {
      transform: translateY(2px) !important;
    }

    .btn-3d {
      box-shadow:
        0 6px 14px -4px rgba(30, 41, 82, 0.22),
        0 3px 0 rgba(15, 23, 42, 0.12),
        inset 0 1px 0 rgba(255, 255, 255, 0.72);
    }
    .btn-3d:hover {
      box-shadow:
        0 10px 20px -6px rgba(30, 41, 82, 0.28),
        0 4px 0 rgba(15, 23, 42, 0.14),
        inset 0 1px 0 rgba(255, 255, 255, 0.85);
    }
    .btn-3d:active {
      box-shadow:
        0 2px 6px -2px rgba(30, 41, 82, 0.20),
        0 1px 0 rgba(15, 23, 42, 0.12),
        inset 0 2px 3px rgba(15, 23, 42, 0.08);
    }
    .dark .btn-3d {
      box-shadow:
        0 8px 18px -6px rgba(0, 0, 0, 0.58),
        0 3px 0 rgba(0, 0, 0, 0.42),
        inset 0 1px 0 rgba(255, 255, 255, 0.14);
    }
    .dark .btn-3d:active {
      box-shadow:
        0 2px 6px rgba(0, 0, 0, 0.5),
        0 1px 0 rgba(0, 0, 0, 0.35),
        inset 0 2px 3px rgba(0, 0, 0, 0.35);
    }

    .btn-3d-primary {
      box-shadow:
        0 10px 22px -6px rgba(79, 70, 229, 0.52),
        0 4px 0 #3730a3,
        inset 0 1px 0 rgba(255, 255, 255, 0.38) !important;
    }
    .btn-3d-primary:hover {
      box-shadow:
        0 14px 28px -6px rgba(79, 70, 229, 0.62),
        0 5px 0 #3730a3,
        inset 0 1px 0 rgba(255, 255, 255, 0.45) !important;
    }
    .btn-3d-primary:active {
      box-shadow:
        0 4px 10px -4px rgba(79, 70, 229, 0.45),
        0 1px 0 #3730a3,
        inset 0 2px 4px rgba(0, 0, 0, 0.22) !important;
    }

    .btn-3d-emerald {
      box-shadow:
        0 8px 18px -5px rgba(5, 150, 105, 0.45),
        0 3px 0 #047857,
        inset 0 1px 0 rgba(255, 255, 255, 0.35) !important;
    }
    .btn-3d-emerald:active {
      box-shadow:
        0 3px 8px -2px rgba(5, 150, 105, 0.38),
        0 1px 0 #047857 !important;
    }

    /* Tactile 3D Calculator Keys */
    .calc-key-3d {
      box-shadow:
        0 4px 8px -2px rgba(15, 23, 42, 0.14),
        0 3px 0 rgba(100, 116, 139, 0.26),
        inset 0 1px 0 rgba(255, 255, 255, 0.85);
    }
    .calc-key-3d:hover {
      box-shadow:
        0 6px 12px -3px rgba(79, 70, 229, 0.22),
        0 4px 0 rgba(99, 102, 241, 0.28),
        inset 0 1px 0 rgba(255, 255, 255, 0.95);
    }
    .calc-key-3d:active {
      box-shadow:
        0 1px 3px rgba(15, 23, 42, 0.18),
        0 1px 0 rgba(100, 116, 139, 0.22),
        inset 0 2px 3px rgba(15, 23, 42, 0.12);
    }
    .dark .calc-key-3d {
      box-shadow:
        0 5px 10px -2px rgba(0, 0, 0, 0.52),
        0 3px 0 rgba(0, 0, 0, 0.58),
        inset 0 1px 0 rgba(255, 255, 255, 0.10);
    }
    .dark .calc-key-3d:active {
      box-shadow:
        0 1px 4px rgba(0, 0, 0, 0.5),
        0 1px 0 rgba(0, 0, 0, 0.48),
        inset 0 2px 4px rgba(0, 0, 0, 0.36);
    }

    /* 3D Icon Badge */
    .icon-3d {
      box-shadow:
        0 10px 20px -6px rgba(79, 70, 229, 0.45),
        inset 0 2px 1px rgba(255, 255, 255, 0.38),
        inset 0 -2px 3px rgba(0, 0, 0, 0.22);
    }

    @media (prefers-reduced-motion: reduce) {
      .card-3d, .card-3d-hero, button {
        transition: none !important;
        transform: none !important;
      }
    }
  </style>
</head>
"""
