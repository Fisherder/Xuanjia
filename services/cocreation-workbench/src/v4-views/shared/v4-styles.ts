import React from 'react';

export const V4_VIEWS_CSS = `
.v4-sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

@keyframes v4-pulse-dot {
  0%, 100% { opacity: 1; transform: scale(1); }
  50% { opacity: 0.42; transform: scale(0.86); }
}

@keyframes v4-shimmer-text {
  0% { background-position: 200% 0; }
  100% { background-position: -200% 0; }
}

@keyframes v4-spin {
  to { transform: rotate(360deg); }
}

@keyframes v4-emerald-sweep {
  0% { transform: translateY(-100%); opacity: 0.4; }
  50% { opacity: 0.9; }
  100% { transform: translateY(220%); opacity: 0.25; }
}

.v4-spin {
  animation: v4-spin 0.9s linear infinite;
}

.v4-live-dot {
  display: inline-block;
  width: 6px;
  height: 6px;
  border-radius: 9999px;
  background: var(--cgpt-accent-brand, #10a37f);
  flex-shrink: 0;
  animation: v4-pulse-dot 1.8s ease-in-out infinite;
}

.v4-icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 32px;
  min-height: 32px;
  padding: 6px;
  border: none;
  border-radius: 8px;
  background: transparent;
  color: var(--cgpt-text-secondary, #5d5d5d);
  cursor: pointer;
  transition: background 140ms var(--cgpt-ease-micro, cubic-bezier(0.2, 0, 0, 1)),
              color 140ms var(--cgpt-ease-micro, cubic-bezier(0.2, 0, 0, 1));
}

.v4-icon-btn:hover:not(:disabled) {
  background: var(--cgpt-bg-hover, rgba(0, 0, 0, 0.05));
  color: var(--cgpt-text-primary, #0d0d0d);
}

.v4-icon-btn:active:not(:disabled),
.v4-icon-btn[aria-pressed="true"] {
  background: var(--cgpt-bg-active, rgba(0, 0, 0, 0.08));
  color: var(--cgpt-text-primary, #0d0d0d);
}

.v4-icon-btn:disabled {
  opacity: 0.38;
  cursor: default;
}

.v4-icon-btn:focus-visible,
.v4-pill-btn:focus-visible,
.v4-return-pill:focus-visible,
.v4-menu-item:focus-visible,
.v4-sidebar-row:focus-visible,
.v4-card-btn:focus-visible {
  outline: 2px solid var(--cgpt-accent-brand, #10a37f);
  outline-offset: 2px;
}

.v4-pill-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 28px;
  padding: 0 11px;
  border-radius: var(--cgpt-radius-pill, 9999px);
  border: 1px solid var(--cgpt-border-default, rgba(0, 0, 0, 0.12));
  background: var(--cgpt-bg-elevated, #ffffff);
  color: var(--cgpt-text-primary, #0d0d0d);
  font: 500 12.5px/1 var(--cgpt-font-sans, ui-sans-serif, system-ui, sans-serif);
  cursor: pointer;
  white-space: nowrap;
  transition: background 140ms ease, border-color 140ms ease, transform 100ms ease;
}

.v4-pill-btn:hover:not(:disabled) {
  background: var(--cgpt-bg-hover, rgba(0, 0, 0, 0.05));
  border-color: var(--cgpt-border-strong, rgba(0, 0, 0, 0.22));
}

.v4-pill-btn:active:not(:disabled) {
  transform: scale(0.98);
}

.v4-pill-btn.is-primary {
  background: var(--cgpt-action-invert-bg, #0d0d0d);
  color: var(--cgpt-text-on-invert, #ffffff);
  border-color: transparent;
}

.v4-pill-btn.is-primary:hover:not(:disabled) {
  opacity: 0.88;
}

.v4-pill-btn.is-danger {
  background: var(--cgpt-status-danger, #d92d20);
  color: var(--cgpt-text-on-danger, #ffffff);
  border-color: transparent;
}

.v4-pill-btn:disabled {
  opacity: 0.45;
  cursor: default;
}

.v4-return-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 28px;
  max-width: 220px;
  padding: 0 10px;
  border-radius: var(--cgpt-radius-pill, 9999px);
  border: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
  background: var(--cgpt-bg-sidebar, #f9f9f9);
  color: var(--cgpt-text-secondary, #5d5d5d);
  font: 500 12.5px/1 var(--cgpt-font-sans, ui-sans-serif, system-ui, sans-serif);
  cursor: pointer;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  transition: background 140ms ease, color 140ms ease, border-color 140ms ease;
}

.v4-return-pill:hover {
  background: var(--cgpt-bg-hover, rgba(0, 0, 0, 0.05));
  border-color: var(--cgpt-border-default, rgba(0, 0, 0, 0.12));
  color: var(--cgpt-text-primary, #0d0d0d);
}

.v4-preview-ribbon {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  min-height: 34px;
  padding: 4px 16px;
  background: var(--cgpt-status-warn-soft, rgba(181, 71, 8, 0.10));
  border-bottom: 1px solid color-mix(in srgb, var(--cgpt-status-warn, #b54708) 28%, transparent);
  color: var(--cgpt-status-warn, #b54708);
  font-size: 12.5px;
  font-weight: 500;
}

.v4-sidebar {
  display: flex;
  flex-direction: column;
  width: var(--cgpt-sidebar-width, 260px);
  height: 100%;
  background: var(--cgpt-bg-sidebar, #f9f9f9);
  color: var(--cgpt-text-primary, #0d0d0d);
  font-family: var(--cgpt-font-sans, ui-sans-serif, system-ui, sans-serif);
  user-select: none;
  box-sizing: border-box;
}

.v4-sidebar-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: var(--cgpt-header-height, 52px);
  padding: 0 8px;
  flex-shrink: 0;
}

.v4-sidebar-top-actions {
  display: flex;
  align-items: center;
  gap: 2px;
}

.v4-sidebar-top .v4-icon-btn {
  width: 36px;
  height: 36px;
}

.v4-sidebar-library-zone {
  padding: 2px 8px 6px;
  flex-shrink: 0;
}

.v4-sidebar-scroll {
  flex: 1 1 0%;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 0 8px 12px;
  scrollbar-gutter: stable;
}

.v4-sidebar-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 28px;
  padding: 0 10px;
  margin-top: 14px;
  font-size: 12px;
  font-weight: 500;
  color: var(--cgpt-text-tertiary, #8f8f8f);
}

.v4-sidebar-section-head:first-child {
  margin-top: 4px;
}

.v4-sidebar-row {
  --row-bg: var(--cgpt-bg-sidebar, #f9f9f9);
  position: relative;
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  height: 36px;
  padding: 0 10px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: var(--cgpt-text-primary, #0d0d0d);
  font-size: 14px;
  line-height: 20px;
  text-align: left;
  cursor: pointer;
  box-sizing: border-box;
  overflow: hidden;
}

.v4-sidebar-row:hover,
.v4-sidebar-row.is-menu-open {
  background: var(--cgpt-bg-hover, rgba(0, 0, 0, 0.05));
  --row-bg: color-mix(in srgb, var(--cgpt-bg-sidebar, #f9f9f9) 93%, var(--cgpt-text-primary, #0d0d0d));
}

.v4-sidebar-row.is-active {
  background: var(--cgpt-bg-active, rgba(0, 0, 0, 0.08));
  font-weight: 500;
  --row-bg: color-mix(in srgb, var(--cgpt-bg-sidebar, #f9f9f9) 89%, var(--cgpt-text-primary, #0d0d0d));
}

.v4-sidebar-row.is-drop-target {
  border-color: var(--cgpt-accent-brand, #10a37f);
  background: rgba(16, 163, 127, 0.1);
}

.v4-row-label-wrap {
  position: relative;
  flex: 1 1 0%;
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
}

.v4-row-fade-mask {
  position: absolute;
  top: 0;
  right: 0;
  bottom: 0;
  width: 28px;
  pointer-events: none;
  background: linear-gradient(90deg, transparent, var(--row-bg) 72%);
}

.v4-row-tail {
  position: relative;
  z-index: 2;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  min-width: 22px;
  flex-shrink: 0;
}

.v4-row-more-btn {
  display: none;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  padding: 0;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--cgpt-text-secondary, #5d5d5d);
  cursor: pointer;
}

.v4-row-more-btn:hover {
  color: var(--cgpt-text-primary, #0d0d0d);
}

.v4-sidebar-row:hover .v4-row-more-btn,
.v4-sidebar-row:focus-within .v4-row-more-btn,
.v4-sidebar-row.is-menu-open .v4-row-more-btn {
  display: inline-flex;
}

.v4-sidebar-row:hover .v4-row-live-only,
.v4-sidebar-row:focus-within .v4-row-live-only,
.v4-sidebar-row.is-menu-open .v4-row-live-only {
  display: none;
}

.v4-inline-rename-input {
  width: 100%;
  height: 26px;
  padding: 0 4px;
  margin: 0;
  border: 1px solid var(--cgpt-border-strong, rgba(0, 0, 0, 0.22));
  border-radius: 5px;
  background: var(--cgpt-bg-primary, #ffffff);
  color: var(--cgpt-text-primary, #0d0d0d);
  font: inherit;
  outline: none;
  box-sizing: border-box;
}

.v4-project-children {
  padding-left: 18px;
  margin: 2px 0 4px;
}

.v4-sidebar-footer {
  height: 56px;
  padding: 8px;
  flex-shrink: 0;
  box-sizing: border-box;
}

.v4-account-capsule {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  height: 40px;
  padding: 0 8px;
  border: none;
  border-radius: 10px;
  background: transparent;
  color: var(--cgpt-text-primary, #0d0d0d);
  font: 500 14px/1.2 var(--cgpt-font-sans, ui-sans-serif, system-ui, sans-serif);
  cursor: pointer;
  text-align: left;
}

.v4-account-capsule:hover {
  background: var(--cgpt-bg-hover, rgba(0, 0, 0, 0.05));
}

.v4-avatar-circle {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  border-radius: 9999px;
  background: var(--cgpt-action-invert-bg, #0d0d0d);
  color: var(--cgpt-text-on-invert, #ffffff);
  font-size: 13px;
  font-weight: 600;
  flex-shrink: 0;
}

.v4-popover-menu {
  position: fixed;
  z-index: 1200;
  min-width: 196px;
  padding: 6px;
  border-radius: var(--cgpt-radius-menu, 12px);
  background: var(--cgpt-bg-elevated, #ffffff);
  box-shadow: var(--cgpt-shadow-popover, 0 10px 30px rgba(0, 0, 0, 0.12), 0 0 0 1px rgba(0, 0, 0, 0.08));
  color: var(--cgpt-text-primary, #0d0d0d);
  font-family: var(--cgpt-font-sans, ui-sans-serif, system-ui, sans-serif);
}

.v4-menu-item {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  min-height: 34px;
  padding: 6px 10px;
  border: none;
  border-radius: 8px;
  background: transparent;
  color: var(--cgpt-text-primary, #0d0d0d);
  font-size: 13.5px;
  text-align: left;
  text-decoration: none;
  cursor: pointer;
  box-sizing: border-box;
}

.v4-menu-item:hover:not(:disabled) {
  background: var(--cgpt-bg-hover, rgba(0, 0, 0, 0.05));
}

.v4-menu-item.is-danger {
  color: var(--cgpt-status-danger, #d92d20);
}

.v4-menu-divider {
  height: 1px;
  margin: 5px 4px;
  background: var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
}

.v4-sticky-header {
  position: sticky;
  top: 0;
  z-index: 20;
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: var(--cgpt-header-height, 52px);
  padding: 0 12px;
  background: var(--cgpt-bg-primary, #ffffff);
  border-bottom: 1px solid transparent;
  transition: border-color 140ms ease;
  flex-shrink: 0;
  box-sizing: border-box;
}

.v4-sticky-header.is-scrolled {
  border-bottom-color: var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
}

.v4-header-left,
.v4-header-right {
  display: flex;
  align-items: center;
  gap: 4px;
}

.v4-model-selector-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 36px;
  padding: 0 10px;
  border: none;
  border-radius: 10px;
  background: transparent;
  color: var(--cgpt-text-primary, #0d0d0d);
  font: 600 16px/1.2 var(--cgpt-font-sans, ui-sans-serif, system-ui, sans-serif);
  cursor: pointer;
}

.v4-model-selector-btn:hover {
  background: var(--cgpt-bg-hover, rgba(0, 0, 0, 0.05));
}

.v4-project-landing {
  flex: 1 1 0%;
  overflow-y: auto;
  padding: 8vh 24px 48px;
}

.v4-project-col {
  max-width: var(--cgpt-thread-max-width, 768px);
  margin: 0 auto;
}

.v4-project-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 24px;
}

.v4-project-title-group {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.v4-project-folder-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 40px;
  border-radius: 12px;
  border: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
  background: var(--cgpt-bg-elevated, #ffffff);
  cursor: pointer;
  flex-shrink: 0;
}

.v4-project-h1 {
  margin: 0;
  font-size: 28px;
  font-weight: 600;
  line-height: 1.25;
  color: var(--cgpt-text-primary, #0d0d0d);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.v4-project-cards-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  margin-top: 16px;
}

@media (max-width: 640px) {
  .v4-project-cards-grid {
    grid-template-columns: 1fr;
  }
}

.v4-project-drawer-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  height: 68px;
  padding: 12px 16px;
  border-radius: var(--cgpt-radius-card, 14px);
  border: 1px solid var(--cgpt-border-default, rgba(0, 0, 0, 0.12));
  background: var(--cgpt-bg-elevated, #ffffff);
  color: var(--cgpt-text-primary, #0d0d0d);
  text-align: left;
  cursor: pointer;
  box-sizing: border-box;
  transition: background 140ms ease, border-color 140ms ease;
}

.v4-project-drawer-card:hover {
  background: var(--cgpt-bg-hover, rgba(0, 0, 0, 0.05));
}

.v4-project-stream {
  margin-top: 28px;
}

.v4-project-stream-title {
  margin: 0 0 8px;
  padding: 0 8px;
  font-size: 12.5px;
  font-weight: 500;
  color: var(--cgpt-text-tertiary, #8f8f8f);
}

.v4-project-thread-row {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 52px;
  padding: 8px 12px;
  border-radius: 12px;
  border-bottom: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.06));
  cursor: pointer;
}

.v4-project-thread-row:hover {
  background: var(--cgpt-bg-hover, rgba(0, 0, 0, 0.05));
}

.v4-stage-wrap {
  position: relative;
  display: flex;
  flex-direction: column;
  flex: 1 1 0%;
  min-height: 0;
}

.v4-scroll-viewport {
  flex: 1 1 0%;
  overflow-y: auto;
  overflow-x: hidden;
  scroll-behavior: auto;
}

.v4-reading-col {
  width: 100%;
  max-width: var(--cgpt-thread-max-width, 768px);
  margin: 0 auto;
  padding: 20px 24px 36px;
  box-sizing: border-box;
}

@media (max-width: 767px) {
  .v4-reading-col {
    padding: 16px 16px 28px;
  }
}

.v4-empty-hero {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding-top: 22vh;
  padding-bottom: 18px;
  text-align: center;
}

.v4-empty-greeting {
  margin: 0;
  font-size: 28px;
  font-weight: 600;
  line-height: 1.3;
  color: var(--cgpt-text-primary, #0d0d0d);
}

.v4-starter-chips-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 8px;
  max-width: var(--cgpt-thread-max-width, 768px);
  margin: 14px auto 0;
  padding: 0 16px;
}

.v4-starter-chip {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  height: 36px;
  padding: 0 14px;
  border-radius: 9999px;
  border: 1px solid var(--cgpt-border-default, rgba(0, 0, 0, 0.12));
  background: var(--cgpt-bg-primary, #ffffff);
  color: var(--cgpt-text-secondary, #5d5d5d);
  font: 400 13.5px/1 var(--cgpt-font-sans, ui-sans-serif, system-ui, sans-serif);
  cursor: pointer;
  transition: background 140ms ease, color 140ms ease, border-color 140ms ease;
}

.v4-starter-chip:hover {
  background: var(--cgpt-bg-hover, rgba(0, 0, 0, 0.05));
  color: var(--cgpt-text-primary, #0d0d0d);
}

.v4-turn-block {
  margin-bottom: 28px;
}

.v4-turn-block.is-offscreen-eligible {
  content-visibility: auto;
  contain-intrinsic-size: auto 180px;
}

.v4-user-turn {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
}

.v4-user-attachments-above {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 6px;
  margin-bottom: 6px;
  max-width: 82%;
}

.v4-user-bubble {
  position: relative;
  width: fit-content;
  max-width: var(--cgpt-user-bubble-max, 70%);
  padding: 12px 16px;
  border-radius: var(--cgpt-radius-bubble, 18px);
  background: var(--cgpt-bg-user-bubble, #f4f4f4);
  color: var(--cgpt-text-primary, #0d0d0d);
  font: 400 16px/1.6 var(--cgpt-font-sans, ui-sans-serif, system-ui, sans-serif);
  white-space: pre-wrap;
  word-break: break-word;
  box-sizing: border-box;
}

.v4-user-bubble-text.is-collapsed {
  max-height: 288px;
  overflow: hidden;
}

.v4-user-collapse-fade {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 32px;
  height: 36px;
  background: linear-gradient(180deg, transparent, var(--cgpt-bg-user-bubble, #f4f4f4) 88%);
  pointer-events: none;
}

.v4-user-expand-toggle {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-top: 6px;
  padding: 2px 6px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--cgpt-text-secondary, #5d5d5d);
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
}

.v4-user-edit-card {
  width: 100%;
  padding: 14px 16px;
  border-radius: var(--cgpt-radius-bubble, 18px);
  background: var(--cgpt-bg-composer, #f4f4f4);
  border: 1px solid var(--cgpt-border-default, rgba(0, 0, 0, 0.12));
  box-sizing: border-box;
}

.v4-user-edit-textarea {
  width: 100%;
  min-height: 68px;
  max-height: 280px;
  padding: 0;
  border: none;
  background: transparent;
  color: var(--cgpt-text-primary, #0d0d0d);
  font: 400 16px/1.6 var(--cgpt-font-sans, ui-sans-serif, system-ui, sans-serif);
  resize: vertical;
  outline: none;
}

.v4-turn-actions {
  display: flex;
  align-items: center;
  gap: 2px;
  min-height: 28px;
  margin-top: 4px;
  opacity: 0;
  transition: opacity 140ms ease;
}

.v4-turn-actions.is-persistent,
.v4-turn-block:hover .v4-turn-actions,
.v4-turn-block:focus-within .v4-turn-actions {
  opacity: 1;
}

.v4-assistant-turn {
  width: 100%;
  color: var(--cgpt-text-primary, #0d0d0d);
  font: 400 16px/1.65 var(--cgpt-font-sans, ui-sans-serif, system-ui, sans-serif);
}

.v4-reasoning-box {
  margin-bottom: 10px;
}

.v4-reasoning-trigger {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 28px;
  padding: 2px 6px 2px 0;
  border: none;
  background: transparent;
  color: var(--cgpt-text-secondary, #5d5d5d);
  font: 500 13.5px/1.4 var(--cgpt-font-sans, ui-sans-serif, system-ui, sans-serif);
  cursor: pointer;
}

.v4-reasoning-trigger:hover {
  color: var(--cgpt-text-primary, #0d0d0d);
}

.v4-shimmer-label {
  background: linear-gradient(
    90deg,
    var(--cgpt-text-secondary, #5d5d5d) 0%,
    var(--cgpt-text-primary, #0d0d0d) 50%,
    var(--cgpt-text-secondary, #5d5d5d) 100%
  );
  background-size: 200% 100%;
  -webkit-background-clip: text;
  background-clip: text;
  -webkit-text-fill-color: transparent;
  animation: v4-shimmer-text 1.8s linear infinite;
}

.v4-reasoning-grid {
  display: grid;
  grid-template-rows: 0fr;
  transition: grid-template-rows 180ms ease;
}

.v4-reasoning-grid.is-open {
  grid-template-rows: 1fr;
}

.v4-reasoning-inner {
  overflow: hidden;
}

.v4-reasoning-timeline {
  margin: 6px 0 10px 7px;
  padding-left: 14px;
  border-left: 1px solid var(--cgpt-border-default, rgba(0, 0, 0, 0.14));
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.v4-reasoning-step {
  font-size: 13.5px;
  line-height: 1.5;
  color: var(--cgpt-text-secondary, #5d5d5d);
}

.v4-prose p {
  margin: 0.75em 0;
}
.v4-prose p:first-child {
  margin-top: 0;
}
.v4-prose p:last-child {
  margin-bottom: 0;
}
.v4-prose h1, .v4-prose h2, .v4-prose h3 {
  font-weight: 600;
  line-height: 1.35;
  margin: 1.1em 0 0.45em;
}
.v4-prose h1 { font-size: 1.45rem; }
.v4-prose h2 { font-size: 1.22rem; }
.v4-prose h3 { font-size: 1.08rem; }
.v4-prose ul, .v4-prose ol {
  padding-inline-start: 1.5rem;
  margin: 0.6em 0;
}
.v4-prose code:not(pre code) {
  padding: 0.15em 0.4em;
  border-radius: 5px;
  background: var(--cgpt-bg-composer, #f4f4f4);
  font: 13.5px/1.4 var(--cgpt-font-mono, ui-monospace, monospace);
}

.v4-code-fence {
  margin: 12px 0;
  border: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
  border-radius: 12px;
  background: var(--cgpt-code-bg, #f9f9f9);
}

.v4-code-sticky-bar {
  position: sticky;
  top: 0;
  z-index: 2;
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 36px;
  padding: 0 12px;
  border-top-left-radius: 11px;
  border-top-right-radius: 11px;
  background: var(--cgpt-code-header-bg, #f0f0f0);
  color: var(--cgpt-text-secondary, #5d5d5d);
  font: 500 12px/1 var(--cgpt-font-sans, ui-sans-serif, system-ui, sans-serif);
}

.v4-code-pre {
  margin: 0;
  padding: 14px 16px;
  overflow-x: auto;
  white-space: pre !important;
  font: 13.5px/1.55 var(--cgpt-font-mono, ui-monospace, monospace);
  font-variant-ligatures: none;
  color: var(--cgpt-text-primary, #0d0d0d);
}

.v4-table-scroller {
  position: relative;
  margin: 12px 0;
  overflow-x: auto;
  border: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
  border-radius: 10px;
}

.v4-table-scroller table {
  width: 100%;
  border-collapse: collapse;
  font-size: 14px;
}

.v4-table-scroller th,
.v4-table-scroller td {
  padding: 8px 12px;
  border-bottom: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
  text-align: left;
}

.v4-table-scroller th {
  background: var(--cgpt-bg-sidebar, #f9f9f9);
  font-weight: 600;
}

.v4-canvas-entry-pill {
  display: flex;
  align-items: center;
  gap: 12px;
  width: min(100%, 420px);
  height: 60px;
  padding: 10px 14px;
  margin: 10px 0;
  border-radius: var(--cgpt-radius-card, 14px);
  border: 1px solid var(--cgpt-border-default, rgba(0, 0, 0, 0.12));
  background: var(--cgpt-bg-elevated, #ffffff);
  color: var(--cgpt-text-primary, #0d0d0d);
  text-align: left;
  cursor: pointer;
  box-sizing: border-box;
  transition: background 140ms ease, border-color 140ms ease, box-shadow 140ms ease;
}

.v4-canvas-entry-pill:hover {
  background: var(--cgpt-bg-hover, rgba(0, 0, 0, 0.05));
}

.v4-canvas-entry-pill.is-active {
  border-color: var(--cgpt-accent-brand, #10a37f);
}

.v4-entry-icon-box {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 36px;
  height: 36px;
  border-radius: 10px;
  background: var(--cgpt-bg-composer, #f4f4f4);
  color: var(--cgpt-text-primary, #0d0d0d);
  flex-shrink: 0;
}

.v4-jump-bottom-pill {
  position: absolute;
  left: 50%;
  bottom: 12px;
  transform: translateX(-50%);
  z-index: 18;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  padding: 0;
  border-radius: 9999px;
  border: 1px solid var(--cgpt-border-default, rgba(0, 0, 0, 0.12));
  background: var(--cgpt-bg-elevated, #ffffff);
  color: var(--cgpt-text-primary, #0d0d0d);
  box-shadow: var(--cgpt-shadow-popover, 0 6px 18px rgba(0, 0, 0, 0.12));
  cursor: pointer;
}

.v4-composer-dock {
  position: relative;
  width: 100%;
  max-width: var(--cgpt-thread-max-width, 768px);
  margin: 0 auto;
  padding: 0 24px max(12px, env(safe-area-inset-bottom));
  box-sizing: border-box;
}

@media (max-width: 767px) {
  .v4-composer-dock {
    padding: 0 16px max(12px, env(safe-area-inset-bottom));
  }
}

.v4-composer-pod {
  display: flex;
  flex-direction: column;
  border-radius: var(--cgpt-radius-composer, 24px);
  background: var(--cgpt-bg-composer, #f4f4f4);
  box-shadow: var(--cgpt-shadow-composer, 0 2px 12px rgba(0, 0, 0, 0.04), 0 0 0 1px rgba(0, 0, 0, 0.08));
  transition: box-shadow 140ms ease;
}

.v4-composer-pod:focus-within {
  box-shadow: 0 4px 18px rgba(0, 0, 0, 0.07), 0 0 0 1px var(--cgpt-border-strong, rgba(0, 0, 0, 0.22));
}

.v4-composer-top-rail {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 14px 2px;
  overflow-x: auto;
  scrollbar-width: none;
}

.v4-composer-top-rail::-webkit-scrollbar {
  display: none;
}

.v4-context-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 10px;
  border-radius: 9999px;
  border: 1px solid var(--cgpt-border-default, rgba(0, 0, 0, 0.12));
  background: var(--cgpt-bg-elevated, #ffffff);
  color: var(--cgpt-text-primary, #0d0d0d);
  font-size: 12.5px;
  white-space: nowrap;
  flex-shrink: 0;
}

.v4-upload-card {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  max-width: 210px;
  height: 48px;
  padding: 6px 10px;
  border-radius: 12px;
  border: 1px solid var(--cgpt-border-default, rgba(0, 0, 0, 0.12));
  background: var(--cgpt-bg-elevated, #ffffff);
  flex-shrink: 0;
  box-sizing: border-box;
}

.v4-composer-textarea {
  width: 100%;
  min-height: 44px;
  max-height: var(--cgpt-composer-max-h, 220px);
  padding: 12px 16px 8px;
  border: none;
  background: transparent;
  color: var(--cgpt-text-primary, #0d0d0d);
  font: 400 16px/24px var(--cgpt-font-sans, ui-sans-serif, system-ui, sans-serif);
  resize: none;
  outline: none;
  box-sizing: border-box;
  overflow-y: auto;
}

.v4-composer-textarea::placeholder {
  color: var(--cgpt-text-tertiary, #8f8f8f);
}

.v4-composer-bottom-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 4px 10px 10px 10px;
}

.v4-composer-left-tools {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  overflow-x: auto;
  scrollbar-width: none;
}

.v4-tool-pill-active {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 28px;
  padding: 0 10px;
  border-radius: 9999px;
  border: none;
  background: var(--cgpt-tool-pill-bg, #e8f3ff);
  color: var(--cgpt-tool-pill-fg, #0969da);
  font: 500 12.5px/1 var(--cgpt-font-sans, ui-sans-serif, system-ui, sans-serif);
  cursor: pointer;
  white-space: nowrap;
}

.v4-send-circle-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  padding: 0;
  border: none;
  border-radius: 9999px;
  background: var(--cgpt-action-invert-bg, #0d0d0d);
  color: var(--cgpt-text-on-invert, #ffffff);
  cursor: pointer;
  flex-shrink: 0;
  transition: transform 140ms var(--cgpt-ease-micro, ease), background 140ms ease, opacity 140ms ease;
}

.v4-send-circle-btn:disabled {
  background: var(--cgpt-action-disabled-bg, #d7d7d7);
  color: var(--cgpt-text-on-invert, #ffffff);
  opacity: 0.6;
  cursor: default;
}

.v4-stop-square {
  width: 10px;
  height: 10px;
  border-radius: 2px;
  background: currentColor;
}

.v4-dropzone-scrim {
  position: fixed;
  inset: 0;
  z-index: 160;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--cgpt-bg-scrim, rgba(0, 0, 0, 0.4));
  backdrop-filter: blur(4px);
}

.v4-dropzone-card {
  padding: 28px 36px;
  border-radius: 20px;
  border: 2px dashed var(--cgpt-border-strong, rgba(0, 0, 0, 0.28));
  background: var(--cgpt-bg-elevated, #ffffff);
  color: var(--cgpt-text-primary, #0d0d0d);
  text-align: center;
  box-shadow: var(--cgpt-shadow-popover);
}

.v4-canvas-root {
  position: relative;
  display: flex;
  flex-direction: column;
  width: 100%;
  height: 100%;
  background: var(--cgpt-bg-primary, #ffffff);
  color: var(--cgpt-text-primary, #0d0d0d);
  border-left: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
  box-sizing: border-box;
  overflow: hidden;
}

.v4-canvas-topbar {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  align-items: center;
  gap: 8px;
  height: var(--cgpt-header-height, 52px);
  padding: 0 12px;
  border-bottom: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
  flex-shrink: 0;
  box-sizing: border-box;
}

.v4-canvas-zone-left {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.v4-canvas-zone-center {
  display: flex;
  align-items: center;
  justify-content: center;
}

.v4-canvas-zone-right {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 4px;
}

.v4-segmented-pill {
  display: inline-flex;
  align-items: center;
  padding: 3px;
  border-radius: 9999px;
  background: var(--cgpt-bg-composer, #f4f4f4);
}

.v4-segmented-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 12px;
  border: none;
  border-radius: 9999px;
  background: transparent;
  color: var(--cgpt-text-secondary, #5d5d5d);
  font: 500 13px/1 var(--cgpt-font-sans, ui-sans-serif, system-ui, sans-serif);
  cursor: pointer;
}

.v4-segmented-item.is-active {
  background: var(--cgpt-bg-elevated, #ffffff);
  color: var(--cgpt-text-primary, #0d0d0d);
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.08);
}

.v4-history-slidebar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  height: 40px;
  padding: 0 14px;
  background: var(--cgpt-bg-sidebar, #f9f9f9);
  border-bottom: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
  font-size: 12.5px;
  flex-shrink: 0;
}

.v4-canvas-body {
  position: relative;
  flex: 1 1 0%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.v4-code-surface {
  position: relative;
  flex: 1 1 0%;
  overflow: auto;
  background: var(--cgpt-code-bg, #f9f9f9);
  font: 13.5px/1.55 var(--cgpt-font-mono, ui-monospace, monospace);
}

.v4-file-dropdown-bar {
  position: sticky;
  top: 10px;
  left: 14px;
  z-index: 6;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  margin: 10px 0 4px 14px;
}

.v4-code-line {
  display: flex;
  align-items: baseline;
  min-height: 21px;
  padding: 0 16px 0 0;
  white-space: pre;
}

.v4-code-line-no {
  display: inline-block;
  width: 44px;
  padding-right: 12px;
  text-align: right;
  color: var(--cgpt-text-tertiary, #8f8f8f);
  user-select: none;
  flex-shrink: 0;
}

.v4-code-line.is-selected {
  background: rgba(56, 139, 253, 0.14);
}

.cgpt-diff-line-add {
  background: var(--cgpt-diff-add-bg, rgba(22, 163, 74, 0.14));
}

.cgpt-diff-line-del {
  background: var(--cgpt-diff-del-bg, rgba(220, 38, 38, 0.12));
  text-decoration: line-through;
  opacity: 0.82;
}

.v4-emerald-sweep-band {
  position: absolute;
  left: 0;
  right: 0;
  height: 54px;
  pointer-events: none;
  background: linear-gradient(180deg, transparent, rgba(16, 163, 127, 0.18), transparent);
  animation: v4-emerald-sweep 1.4s linear infinite;
}

.v4-magic-wand-dock {
  position: absolute;
  right: 20px;
  bottom: 20px;
  z-index: 15;
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 8px;
}

.v4-wand-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 40px;
  border-radius: 9999px;
  border: 1px solid var(--cgpt-border-default, rgba(0, 0, 0, 0.12));
  background: var(--cgpt-bg-elevated, #ffffff);
  color: var(--cgpt-text-primary, #0d0d0d);
  box-shadow: var(--cgpt-shadow-popover);
  cursor: pointer;
}

.v4-preview-corner-dock {
  position: absolute;
  right: 16px;
  bottom: 16px;
  z-index: 16;
  display: flex;
  align-items: center;
  gap: 8px;
}

.v4-modal-backdrop {
  position: fixed;
  inset: 0;
  z-index: 140;
  display: flex;
  align-items: flex-start;
  justify-content: center;
  padding: 12vh 16px 24px;
  background: var(--cgpt-bg-scrim, rgba(0, 0, 0, 0.4));
  box-sizing: border-box;
}

.v4-modal-card {
  width: 100%;
  max-width: 640px;
  max-height: 78vh;
  display: flex;
  flex-direction: column;
  border-radius: var(--cgpt-radius-card, 14px);
  background: var(--cgpt-bg-elevated, #ffffff);
  color: var(--cgpt-text-primary, #0d0d0d);
  box-shadow: var(--cgpt-shadow-popover);
  overflow: hidden;
}

.v4-cmdk-card {
  max-width: 640px;
  max-height: 480px;
}

.v4-library-card {
  max-width: 880px;
  max-height: 82vh;
}

.v4-settings-card {
  max-width: 740px;
  height: min(540px, 80vh);
  flex-direction: row;
}

@media (max-width: 680px) {
  .v4-settings-card {
    flex-direction: column;
    height: 84vh;
  }
}

.v4-toast-bottom {
  position: fixed;
  left: 50%;
  bottom: 24px;
  transform: translateX(-50%);
  z-index: 180;
  display: inline-flex;
  align-items: center;
  gap: 12px;
  height: 40px;
  padding: 0 16px;
  border-radius: 9999px;
  background: var(--cgpt-action-invert-bg, #0d0d0d);
  color: var(--cgpt-text-on-invert, #ffffff);
  font: 500 13.5px/1 var(--cgpt-font-sans, ui-sans-serif, system-ui, sans-serif);
  box-shadow: var(--cgpt-shadow-popover);
}

:host([data-motion="reduced"]) *,
[data-motion="reduced"] * {
  animation-duration: 0.01ms !important;
  transition-duration: 120ms !important;
}

.v4-grade-card {
  margin: 12px 0 8px;
  border-radius: var(--cgpt-radius-card, 14px);
  border: 1px solid var(--cgpt-border-default, rgba(0, 0, 0, 0.12));
  background: var(--cgpt-bg-elevated, #ffffff);
  color: var(--cgpt-text-primary, #0d0d0d);
  box-shadow: 0 2px 10px rgba(0, 0, 0, 0.04);
  overflow: visible;
}

.v4-grade-card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 12px 14px;
  border-bottom: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
}

.v4-grade-head-main {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  flex: 1 1 260px;
  min-width: 0;
}

.v4-grade-icon-box {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  border-radius: 10px;
  background: rgba(16, 163, 127, 0.10);
  flex-shrink: 0;
}

.v4-grade-title-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.v4-grade-title {
  font-size: 14.5px;
  font-weight: 600;
  line-height: 1.3;
  color: var(--cgpt-text-primary, #0d0d0d);
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.v4-grade-badge {
  display: inline-flex;
  align-items: center;
  height: 20px;
  padding: 0 7px;
  border-radius: 9999px;
  font-size: 11px;
  font-weight: 500;
  white-space: nowrap;
}

.v4-grade-badge.is-draft {
  background: var(--cgpt-bg-composer, #f4f4f4);
  color: var(--cgpt-text-secondary, #5d5d5d);
}

.v4-grade-badge.is-saved {
  background: var(--cgpt-tool-pill-bg, #e8f3ff);
  color: var(--cgpt-tool-pill-fg, #0969da);
}

.v4-grade-badge.is-published {
  background: rgba(16, 163, 127, 0.14);
  color: var(--cgpt-accent-brand, #10a37f);
}

.v4-grade-badge.is-version {
  border: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
  background: transparent;
  color: var(--cgpt-text-secondary, #5d5d5d);
  font-variant-numeric: tabular-nums;
}

.v4-grade-stats-line {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-top: 3px;
  font-size: 12px;
  color: var(--cgpt-text-secondary, #5d5d5d);
  font-variant-numeric: tabular-nums;
}

.v4-grade-warn-text {
  color: var(--cgpt-status-warn, #b54708);
  font-weight: 500;
}

.v4-grade-head-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.v4-grade-inline-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  padding: 8px 14px;
  background: var(--cgpt-bg-sidebar, #f9f9f9);
  border-bottom: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
}

.v4-grade-search-box {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 9px;
  min-width: 170px;
  flex: 1 1 180px;
  max-width: 260px;
  border-radius: 9999px;
  border: 1px solid var(--cgpt-border-default, rgba(0, 0, 0, 0.12));
  background: var(--cgpt-bg-elevated, #ffffff);
}

.v4-grade-search-box input {
  flex: 1;
  min-width: 0;
  border: none;
  background: transparent;
  color: var(--cgpt-text-primary, #0d0d0d);
  font-size: 12.5px;
  outline: none;
}

.v4-grade-filter-pills {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}

.v4-grade-table-wrap {
  position: relative;
  overflow-x: auto;
  overflow-y: hidden;
}

.v4-grade-table-wrap.is-expanded {
  overflow-y: auto;
}

.v4-grade-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}

.v4-grade-table thead {
  position: sticky;
  top: 0;
  z-index: 3;
}

.v4-grade-table th {
  padding: 7px 10px;
  text-align: left;
  font-size: 12px;
  font-weight: 600;
  color: var(--cgpt-text-secondary, #5d5d5d);
  background: var(--cgpt-bg-sidebar, #f9f9f9);
  border-bottom: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
  white-space: nowrap;
}

.v4-grade-table th.is-group-head {
  text-align: center;
  border-left: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.06));
}

.v4-grade-table th.is-sub-head {
  font-size: 11.5px;
  font-weight: 500;
}

.v4-grade-table th.is-num-col,
.v4-grade-table td.is-num-col {
  text-align: right;
  white-space: nowrap;
}

.v4-grade-table td {
  padding: 7px 10px;
  border-bottom: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.06));
  color: var(--cgpt-text-primary, #0d0d0d);
  vertical-align: middle;
}

.v4-grade-row.is-clickable {
  cursor: pointer;
}

.v4-grade-row:hover {
  background: var(--cgpt-bg-hover, rgba(0, 0, 0, 0.04));
}

.v4-grade-row.is-selected {
  background: var(--cgpt-bg-active, rgba(0, 0, 0, 0.07));
}

.v4-grade-table td.is-mono-cell {
  font-family: var(--cgpt-font-mono, ui-monospace, monospace);
  font-size: 12px;
  color: var(--cgpt-text-secondary, #5d5d5d);
  white-space: nowrap;
}

.v4-grade-orphan-tag {
  display: inline-block;
  margin-left: 5px;
  padding: 0 5px;
  border-radius: 4px;
  background: rgba(181, 71, 8, 0.12);
  color: var(--cgpt-status-warn, #b54708);
  font-family: var(--cgpt-font-sans, ui-sans-serif, system-ui, sans-serif);
  font-size: 10.5px;
  font-weight: 500;
}

.v4-grade-name-cell {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-weight: 500;
  white-space: nowrap;
}

.v4-grade-attention-dot {
  display: inline-flex;
  align-items: center;
  color: var(--cgpt-status-warn, #b54708);
}

.v4-grade-score-val {
  font-weight: 600;
}

.v4-grade-score-val.is-missing {
  font-weight: 400;
  color: var(--cgpt-text-tertiary, #8f8f8f);
}

.v4-grade-delta-pos {
  display: inline-block;
  margin-left: 4px;
  padding: 0 5px;
  border-radius: 9999px;
  background: var(--cgpt-diff-add-bg, rgba(22, 163, 74, 0.14));
  color: var(--cgpt-accent-brand, #10a37f);
  font-size: 11px;
  font-weight: 600;
}

.v4-grade-delta-neg {
  display: inline-block;
  margin-left: 4px;
  padding: 0 5px;
  border-radius: 9999px;
  background: var(--cgpt-diff-del-bg, rgba(220, 38, 38, 0.12));
  color: var(--cgpt-status-danger, #d92d20);
  font-size: 11px;
  font-weight: 600;
}

.v4-grade-fade-bar {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  width: 100%;
  height: 36px;
  border: none;
  border-bottom: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
  background: linear-gradient(180deg, transparent, var(--cgpt-bg-sidebar, #f9f9f9) 85%);
  color: var(--cgpt-text-secondary, #5d5d5d);
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
}

.v4-grade-fade-bar:hover {
  color: var(--cgpt-text-primary, #0d0d0d);
}

.v4-grade-detail-row td {
  padding: 0;
  background: var(--cgpt-bg-sidebar, #f9f9f9);
}

.v4-grade-detail-box {
  padding: 10px 14px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.v4-grade-attention-banner {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  padding: 6px 10px;
  border-radius: 8px;
  background: rgba(181, 71, 8, 0.10);
  color: var(--cgpt-status-warn, #b54708);
  font-size: 12.5px;
  line-height: 1.45;
}

.v4-grade-detail-grid {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 1fr);
  gap: 10px;
}

@media (max-width: 600px) {
  .v4-grade-detail-grid {
    grid-template-columns: 1fr;
  }
}

.v4-grade-detail-label {
  font-size: 11.5px;
  font-weight: 500;
  color: var(--cgpt-text-tertiary, #8f8f8f);
  margin-bottom: 2px;
}

.v4-grade-detail-text {
  font-size: 12.5px;
  line-height: 1.5;
  color: var(--cgpt-text-primary, #0d0d0d);
}

.v4-grade-detail-files-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.v4-grade-detail-files-list {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.v4-grade-file-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 8px;
  border-radius: 9999px;
  border: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
  background: var(--cgpt-bg-elevated, #ffffff);
  font-size: 11.5px;
  color: var(--cgpt-text-primary, #0d0d0d);
}

.v4-grade-file-meta,
.v4-grade-muted-text {
  font-size: 11.5px;
  color: var(--cgpt-text-tertiary, #8f8f8f);
}

.v4-grade-empty-body {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 24px 16px;
  font-size: 13px;
  color: var(--cgpt-text-secondary, #5d5d5d);
}

.v4-grade-inline-error {
  padding: 6px 14px;
  font-size: 12px;
  color: var(--cgpt-status-danger, #d92d20);
  background: rgba(217, 45, 32, 0.08);
}

.v4-grade-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 14px;
  background: var(--cgpt-bg-sidebar, #f9f9f9);
  border-bottom-left-radius: var(--cgpt-radius-card, 14px);
  border-bottom-right-radius: var(--cgpt-radius-card, 14px);
}

.v4-grade-footer-left {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.v4-grade-manage-link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12.5px;
  font-weight: 500;
  color: var(--cgpt-accent-brand, #10a37f);
  text-decoration: none;
}

.v4-grade-manage-link:hover {
  text-decoration: underline;
}

.v4-grade-plugin {
  display: flex;
  flex-direction: column;
  flex: 1 1 0%;
  min-height: 0;
  background: var(--cgpt-bg-primary, #ffffff);
  color: var(--cgpt-text-primary, #0d0d0d);
}

.v4-grade-plugin-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 16px;
  border-bottom: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
  background: var(--cgpt-bg-sidebar, #f9f9f9);
  flex-shrink: 0;
}

.v4-grade-plugin-filters {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  padding: 8px 16px;
  border-bottom: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
  flex-shrink: 0;
}

.v4-grade-plugin-split {
  display: flex;
  flex: 1 1 0%;
  min-height: 0;
  overflow: hidden;
}

.v4-grade-plugin-table-pane {
  flex: 1 1 0%;
  min-width: 0;
  overflow: auto;
}

.v4-grade-plugin-detail-pane {
  width: min(360px, 44%);
  min-width: 280px;
  border-left: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
  background: var(--cgpt-bg-sidebar, #f9f9f9);
  display: flex;
  flex-direction: column;
  min-height: 0;
}

@media (max-width: 900px) {
  .v4-grade-plugin-split {
    flex-direction: column;
  }
  .v4-grade-plugin-detail-pane {
    width: 100%;
    min-width: 0;
    max-height: 46%;
    border-left: none;
    border-top: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
  }
}

.v4-grade-score-edit-input {
  width: 60px;
  height: 24px;
  padding: 0 6px;
  border-radius: 6px;
  border: 1px solid var(--cgpt-accent-brand, #10a37f);
  background: var(--cgpt-bg-primary, #ffffff);
  color: var(--cgpt-text-primary, #0d0d0d);
  font: 600 12.5px/1 var(--cgpt-font-sans, ui-sans-serif, system-ui, sans-serif);
  font-variant-numeric: tabular-nums;
  text-align: right;
  outline: none;
}

.v4-grade-score-btn {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 3px;
  padding: 2px 6px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: inherit;
  font: inherit;
  cursor: pointer;
}

.v4-grade-score-btn:hover {
  border-color: var(--cgpt-border-default, rgba(0, 0, 0, 0.14));
  background: var(--cgpt-bg-elevated, #ffffff);
}

.v4-grade-file-preview-box {
  margin: 0;
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
  background: var(--cgpt-code-bg, #f9f9f9);
  color: var(--cgpt-text-primary, #0d0d0d);
  font: 12.5px/1.55 var(--cgpt-font-mono, ui-monospace, monospace);
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 260px;
  overflow: auto;
}

.v4-auto-verified-badge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 22px;
  padding: 0 8px;
  border-radius: 9999px;
  background: rgba(16, 163, 127, 0.12);
  color: var(--cgpt-accent-brand, #10a37f);
  font-size: 11.5px;
  font-weight: 500;
  white-space: nowrap;
  flex-shrink: 0;
}

.v4-canvas-error-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 14px;
  background: rgba(217, 45, 32, 0.08);
  border-bottom: 1px solid rgba(217, 45, 32, 0.18);
  color: var(--cgpt-status-danger, #d92d20);
  font-size: 12.5px;
  flex-shrink: 0;
}

.v4-demo-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  padding: 8px 14px;
  border-bottom: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
  background: var(--cgpt-bg-sidebar, #f9f9f9);
  flex-shrink: 0;
}

.v4-demo-toolbar-left {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
  font-size: 12.5px;
  color: var(--cgpt-text-secondary, #5d5d5d);
}

.v4-demo-toolbar-label {
  font-weight: 500;
  color: var(--cgpt-text-primary, #0d0d0d);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.v4-demo-toolbar-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.v4-demo-loading-overlay {
  position: absolute;
  inset: 0;
  z-index: 4;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  background: color-mix(in srgb, var(--cgpt-bg-primary, #ffffff) 88%, transparent);
  color: var(--cgpt-text-secondary, #5d5d5d);
  font-size: 13px;
  pointer-events: none;
}

.v4-demo-error-box {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 28px 20px;
  text-align: center;
  color: var(--cgpt-text-primary, #0d0d0d);
  background: var(--cgpt-bg-primary, #ffffff);
}

.v4-composer-quick-demo-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 28px;
  padding: 0 10px;
  border-radius: 9999px;
  border: 1px solid var(--cgpt-border-default, rgba(0, 0, 0, 0.12));
  background: var(--cgpt-bg-elevated, #ffffff);
  color: var(--cgpt-text-secondary, #5d5d5d);
  font: 500 12.5px/1 var(--cgpt-font-sans, ui-sans-serif, system-ui, sans-serif);
  cursor: pointer;
  white-space: nowrap;
  transition: background 140ms ease, color 140ms ease, border-color 140ms ease;
}

.v4-composer-quick-demo-btn:hover {
  background: var(--cgpt-bg-hover, rgba(0, 0, 0, 0.05));
  color: var(--cgpt-text-primary, #0d0d0d);
  border-color: var(--cgpt-border-strong, rgba(0, 0, 0, 0.22));
}

.v4-artifact-card {
  margin: 12px 0 8px;
  border-radius: var(--cgpt-radius-card, 14px);
  border: 1px solid var(--cgpt-border-default, rgba(0, 0, 0, 0.12));
  background: var(--cgpt-bg-elevated, #ffffff);
  color: var(--cgpt-text-primary, #0d0d0d);
  box-shadow: 0 2px 10px rgba(0, 0, 0, 0.04);
  overflow: hidden;
}

.v4-artifact-card.is-streaming {
  border-color: color-mix(in srgb, var(--cgpt-accent-brand, #10a37f) 38%, var(--cgpt-border-default, rgba(0, 0, 0, 0.12)));
}

.v4-artifact-card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 12px 14px;
  border-bottom: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
}

.v4-artifact-head-main {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  flex: 1 1 260px;
  min-width: 0;
}

.v4-artifact-icon-box {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  border-radius: 10px;
  background: rgba(16, 163, 127, 0.10);
  flex-shrink: 0;
}

.v4-artifact-title-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.v4-artifact-title {
  font-size: 14.5px;
  font-weight: 600;
  line-height: 1.3;
  color: var(--cgpt-text-primary, #0d0d0d);
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.v4-artifact-subtitle {
  margin-top: 3px;
  font-size: 12.5px;
  line-height: 1.45;
  color: var(--cgpt-text-secondary, #5d5d5d);
}

.v4-artifact-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 20px;
  padding: 0 7px;
  border-radius: 9999px;
  font-size: 11px;
  font-weight: 500;
  white-space: nowrap;
}

.v4-artifact-pill.is-type {
  background: var(--cgpt-bg-composer, #f4f4f4);
  color: var(--cgpt-text-secondary, #5d5d5d);
}

.v4-artifact-pill.is-version {
  border: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
  background: transparent;
  color: var(--cgpt-text-secondary, #5d5d5d);
  font-variant-numeric: tabular-nums;
}

.v4-artifact-pill.is-verified,
.v4-artifact-pill.is-progress {
  background: rgba(16, 163, 127, 0.13);
  color: var(--cgpt-accent-brand, #10a37f);
  font-variant-numeric: tabular-nums;
}

.v4-artifact-head-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.v4-artifact-timer {
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: var(--cgpt-text-tertiary, #8f8f8f);
  padding-top: 2px;
  flex-shrink: 0;
}

.v4-artifact-progress-body {
  padding: 12px 14px 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  background: var(--cgpt-bg-sidebar, #f9f9f9);
}

.v4-artifact-progress-track {
  width: 100%;
  height: 6px;
  border-radius: 9999px;
  background: var(--cgpt-bg-composer, #ececec);
  overflow: hidden;
}

.v4-artifact-progress-fill {
  height: 100%;
  border-radius: 9999px;
  background: var(--cgpt-accent-brand, #10a37f);
  transition: width 320ms ease;
}

.v4-artifact-stepper {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}

@media (max-width: 640px) {
  .v4-artifact-stepper {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

.v4-artifact-step {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  color: var(--cgpt-text-tertiary, #8f8f8f);
  min-width: 0;
}

.v4-artifact-step.is-active {
  color: var(--cgpt-text-primary, #0d0d0d);
  font-weight: 500;
}

.v4-artifact-step.is-done {
  color: var(--cgpt-text-secondary, #5d5d5d);
}

.v4-artifact-step-dot {
  width: 7px;
  height: 7px;
  margin: 0 3px;
  border-radius: 9999px;
  background: var(--cgpt-border-strong, rgba(0, 0, 0, 0.2));
  flex-shrink: 0;
}

.v4-artifact-retry-note {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 10px;
  border-radius: 8px;
  background: rgba(181, 71, 8, 0.10);
  color: var(--cgpt-status-warn, #b54708);
  font-size: 12px;
}

.v4-artifact-inline-preview {
  display: flex;
  flex-direction: column;
  background: var(--cgpt-bg-primary, #ffffff);
}

.v4-artifact-preview-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  padding: 7px 12px;
  background: var(--cgpt-bg-sidebar, #f9f9f9);
  border-bottom: 1px solid var(--cgpt-border-subtle, rgba(0, 0, 0, 0.08));
}

.v4-artifact-preview-bar-label {
  font-size: 12px;
  font-weight: 500;
  color: var(--cgpt-text-secondary, #5d5d5d);
}

.v4-artifact-inline-iframe {
  width: 100%;
  height: 460px;
  border: none;
  display: block;
  background: #ffffff;
}

.v4-artifact-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 14px;
  background: var(--cgpt-bg-sidebar, #f9f9f9);
}

.v4-artifact-footer-left {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
`;

export function V4ViewsStyleInjector() {
  return React.createElement('style', { 'data-v4-views-css': 'true' }, V4_VIEWS_CSS);
}
