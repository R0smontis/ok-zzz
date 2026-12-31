#include "flutter_window.h"

#include <optional>
#include <shellapi.h>
#include <commctrl.h>
#include <windowsx.h>
#include <flutter/method_channel.h>
#include <flutter/standard_method_codec.h>

#include "flutter/generated_plugin_registrant.h"
#include "resource.h"

namespace {
// Keep resize, the system menu, dragging and double-click in Windows. Only
// the caption buttons and the rest of the client are handled by Flutter.
LRESULT CaptionHit(HWND window, LPARAM location) {
  POINT point = {GET_X_LPARAM(location), GET_Y_LPARAM(location)};
  ScreenToClient(window, &point);
  RECT bounds{};
  GetClientRect(window, &bounds);
  const int dpi = GetDpiForWindow(window);
  if (point.y >= MulDiv(36, dpi, 96)) return HTCLIENT;
  const int edge = MulDiv(6, dpi, 96);
  if (!IsZoomed(window) && point.y < edge) {
    if (point.x < edge) return HTTOPLEFT;
    if (point.x >= bounds.right - edge) return HTTOPRIGHT;
    return HTTOP;
  }
  // While a dialog is up, Flutter's barrier owns the whole caption too.
  if (GetPropW(window, L"OkZzzCaptionCovered")) return HTCLIENT;
  if (point.x < MulDiv(38, dpi, 96)) return HTSYSMENU;
  return point.x < bounds.right - MulDiv(3 * 46, dpi, 96) ? HTCAPTION : HTCLIENT;
}

LRESULT CALLBACK ViewProc(HWND view, UINT message, WPARAM wp, LPARAM lp,
                          UINT_PTR id, DWORD_PTR) {
  if (message == WM_NCHITTEST && CaptionHit(GetParent(view), lp) != HTCLIENT)
    return HTTRANSPARENT;
  if (message == WM_NCDESTROY) RemoveWindowSubclass(view, ViewProc, id);
  return DefSubclassProc(view, message, wp, lp);
}

constexpr UINT kTrayMessage = WM_APP + 32;
constexpr UINT_PTR kNotificationTimer = 0x5A5A;
const UINT kTaskbarCreated = RegisterWindowMessageW(L"TaskbarCreated");

NOTIFYICONDATAW TrayData(HWND hwnd) {
  NOTIFYICONDATAW icon{};
  icon.cbSize = sizeof(icon);
  icon.hWnd = hwnd;
  icon.uID = 1;
  return icon;
}
}

bool FlutterWindow::TrayIcon(HWND hwnd, DWORD operation) {
  if (operation == NIM_ADD && tray_added_) return true;
  auto icon = TrayData(hwnd);
  icon.uFlags = NIF_ICON | NIF_MESSAGE | NIF_TIP;
  icon.uCallbackMessage = kTrayMessage;
  icon.hIcon = LoadIconW(GetModuleHandleW(nullptr), MAKEINTRESOURCEW(IDI_APP_ICON));
  wcscpy_s(icon.szTip, L"ok-zzz");
  const bool ok = Shell_NotifyIconW(operation, &icon) != FALSE;
  tray_added_ = operation == NIM_ADD && ok;
  return ok;
}

bool FlutterWindow::Notify(HWND hwnd, const std::string& message) {
  auto icon = TrayData(hwnd);
  icon.uFlags = NIF_INFO;
  icon.dwInfoFlags = NIIF_INFO | NIIF_RESPECT_QUIET_TIME;
  wcscpy_s(icon.szInfoTitle, L"ok-zzz");
  if (message.empty() || !MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS,
      message.c_str(), -1, icon.szInfo, _countof(icon.szInfo))) return false;
  if (!TrayIcon(hwnd, NIM_ADD)) return false;
  // A visible window only needs the icon while Windows displays the banner.
  // Reset the timer on each message, as a suppressed banner may send no callback.
  if (Shell_NotifyIconW(NIM_MODIFY, &icon)) {
    if (!hidden_) SetTimer(hwnd, kNotificationTimer, 30000, nullptr);
    return true;
  }
  if (!hidden_) TrayIcon(hwnd, NIM_DELETE);
  return false;
}

FlutterWindow::FlutterWindow(const flutter::DartProject& project)
    : project_(project) {}

FlutterWindow::~FlutterWindow() {}

void FlutterWindow::SetKeyBinding(bool active) {
  // An IME can consume letter keys before Flutter sees a KeyDownEvent.
  // Detach only this view's context, and restore the exact previous one.
  HWND view = flutter_controller_->view()->GetNativeWindow();
  if (active && !binding_ime_) {
    binding_ime_ = ImmAssociateContext(view, nullptr);
  } else if (!active && binding_ime_) {
    ImmAssociateContext(view, binding_ime_);
    binding_ime_ = nullptr;
  }
}

bool FlutterWindow::OnCreate() {
  if (!Win32Window::OnCreate()) {
    return false;
  }

  RECT frame = GetClientArea();

  // The size here must match the window dimensions to avoid unnecessary surface
  // creation / destruction in the startup path.
  flutter_controller_ = std::make_unique<flutter::FlutterViewController>(
      frame.right - frame.left, frame.bottom - frame.top, project_);
  // Ensure that basic setup of the controller was successful.
  if (!flutter_controller_->engine() || !flutter_controller_->view()) {
    return false;
  }
  RegisterPlugins(flutter_controller_->engine());
  flutter::MethodChannel<flutter::EncodableValue> channel(
      flutter_controller_->engine()->messenger(), "ok_zzz/window",
      &flutter::StandardMethodCodec::GetInstance());
  channel.SetMethodCallHandler([this](const auto& call, auto result) {
    auto flag = std::get_if<bool>(call.arguments());
    if (call.method_name() == "theme") {
      SetThemeMode(flag ? (*flag ? 1 : 0) : -1);
      result->Success();
    } else if (call.method_name() == "keyBinding" && flag) {
      SetKeyBinding(*flag);
      result->Success();
    } else if (call.method_name() == "captionCovered" && flag) {
      if (*flag) {
        SetPropW(GetHandle(), L"OkZzzCaptionCovered", GetHandle());
      } else {
        RemovePropW(GetHandle(), L"OkZzzCaptionCovered");
      }
      result->Success();
    } else if (call.method_name() == "isMaximized") {
      result->Success(flutter::EncodableValue(IsZoomed(GetHandle()) != FALSE));
    } else if (call.method_name() == "minimize" ||
               call.method_name() == "maximize" ||
               call.method_name() == "close") {
      const auto window = GetHandle();
      const auto command = call.method_name() == "close" ? SC_CLOSE :
          call.method_name() == "minimize" ? SC_MINIMIZE :
          IsZoomed(window) ? SC_RESTORE : SC_MAXIMIZE;
      PostMessage(window, WM_SYSCOMMAND, command, 0);
      result->Success();
    } else if (call.method_name() == "notify") {
      const auto* message = std::get_if<std::string>(call.arguments());
      if (message && Notify(GetHandle(), *message)) {
        result->Success();
      } else {
        result->Error("notification_failed", "Shell_NotifyIconW failed");
      }
    } else if (call.method_name() == "tray" && flag) {
      close_to_tray_ = *flag;
      result->Success();
    } else {
      result->NotImplemented();
    }
  });
  HWND view = flutter_controller_->view()->GetNativeWindow();
  SetChildContent(view);
  SetWindowSubclass(view, ViewProc, 1, 0);

  flutter_controller_->engine()->SetNextFrameCallback([&]() {
    this->Show();
  });

  // Flutter can complete the first frame before the "show window" callback is
  // registered. The following call ensures a frame is pending to ensure the
  // window is shown. It is a no-op if the first frame hasn't completed yet.
  flutter_controller_->ForceRedraw();

  return true;
}

void FlutterWindow::OnDestroy() {
  if (flutter_controller_) {
    if (binding_ime_) SetKeyBinding(false);
    flutter_controller_ = nullptr;
  }

  Win32Window::OnDestroy();
}

LRESULT
FlutterWindow::MessageHandler(HWND hwnd, UINT const message,
                              WPARAM const wparam,
                              LPARAM const lparam) noexcept {
  if (message == WM_NCCALCSIZE) {
    // Preserve the resize borders and maximized work area. Replace just the
    // native caption, including on Windows 10 without custom DWM colors.
    auto& client = wparam ? reinterpret_cast<NCCALCSIZE_PARAMS*>(lparam)->rgrc[0]
                          : *reinterpret_cast<RECT*>(lparam);
    const RECT frame = client;
    DefWindowProc(hwnd, message, wparam, lparam);
    if (!IsIconic(hwnd)) {
      client.top = frame.top + (IsZoomed(hwnd) ? client.left - frame.left : 1);
    }
    return 0;
  }
  if (message == WM_NCHITTEST) {
    const auto hit = DefWindowProc(hwnd, message, wparam, lparam);
    if (hit == HTCLIENT || hit == HTCAPTION || hit == HTSYSMENU ||
        hit == HTMINBUTTON || hit == HTMAXBUTTON || hit == HTCLOSE)
      return CaptionHit(hwnd, lparam);
    return hit;
  }
  if (message == WM_CLOSE && close_to_tray_ && TrayIcon(hwnd, NIM_ADD)) {
    hidden_ = true;
    ShowWindow(hwnd, SW_HIDE);
    return 0;
  }
  if (message == kTaskbarCreated) {
    tray_added_ = false;
    if (hidden_ && !TrayIcon(hwnd, NIM_ADD)) {
      hidden_ = false;
      ShowWindow(hwnd, SW_SHOWNOACTIVATE);
    }
  }
  if (message == WM_TIMER && wparam == kNotificationTimer) {
    KillTimer(hwnd, kNotificationTimer);
    if (!hidden_ && tray_added_) TrayIcon(hwnd, NIM_DELETE);
    return 0;
  }
  if (tray_added_ && message == WM_DESTROY) {
    TrayIcon(hwnd, NIM_DELETE);
  }
  if (message == kTrayMessage) {
    int action = (lparam == WM_LBUTTONUP || lparam == NIN_BALLOONUSERCLICK) ? 1 : 0;
    if (lparam == WM_RBUTTONUP) {
      HMENU menu = CreatePopupMenu();
      AppendMenuW(menu, MF_STRING, 1, L"\u6253\u5f00 ok-zzz");
      AppendMenuW(menu, MF_STRING, 2, L"\u9000\u51fa");
      POINT point{};
      GetCursorPos(&point);
      SetForegroundWindow(hwnd);
      action = TrackPopupMenu(menu, TPM_RETURNCMD | TPM_RIGHTBUTTON,
                              point.x, point.y, 0, hwnd, nullptr);
      DestroyMenu(menu);
    }
    if (action == 1) {
      TrayIcon(hwnd, NIM_DELETE);
      hidden_ = false;
      if (!IsWindowVisible(hwnd) || IsIconic(hwnd)) ShowWindow(hwnd, SW_RESTORE);
      SetForegroundWindow(hwnd);
    } else if (action == 2) {
      DestroyWindow(hwnd);
    }
    return 0;
  }
  // Give Flutter, including plugins, an opportunity to handle window messages.
  if (flutter_controller_) {
    std::optional<LRESULT> result =
        flutter_controller_->HandleTopLevelWindowProc(hwnd, message, wparam,
                                                      lparam);
    if (result) {
      return *result;
    }
  }

  switch (message) {
    case WM_FONTCHANGE:
      flutter_controller_->engine()->ReloadSystemFonts();
      break;
  }

  return Win32Window::MessageHandler(hwnd, message, wparam, lparam);
}
