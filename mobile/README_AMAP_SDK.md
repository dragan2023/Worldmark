# 山河印迹 · 移动端高德原生 SDK 接入与构建指南

本项目已在代码层完成 **Expo Config Plugin 配置、EAS Build Profile、隐私合规弹窗（国内上架红线）、`expo-gaode-map` 运行时探测与优雅回退、以及 200m 地理围栏自动伴游**。

在 **Expo Go** 下可直接使用 `expo-location` + 高德 GCJ-02 距离雷达列表运行；如需启用 **高德原生 3D 地图（`MapView`）与原生混合定位/围栏**，请按以下步骤完成原生构建：

---

## 1. 申请高德开放平台原生 Key

登录 [高德开放平台控制台](https://console.amap.com/) → 应用管理 → 我的应用 → 创建新应用，分别添加以下两个 Key：

1. **Android 端 Key（高德地图 SDK）**
   - 包名（Package Name）：`com.worldmark.mobile`（见 `mobile/app.json` 中 `expo.android.package`）
   - 发布版 / 调试版 SHA1：通过 `keytool -list -v -keystore <your-keystore>` 或 `eas credentials` 获取
2. **iOS 端 Key（高德地图 SDK）**
   - Bundle ID：`com.worldmark.mobile`（见 `mobile/app.json` 中 `expo.ios.bundleIdentifier`）

> **安全红线**：严禁将真实 Key 提交至 Git 仓库，请通过本地 `.env` 或 EAS Secrets/Environment 注入。

---

## 2. 安装 `expo-gaode-map` 与配置环境变量

```bash
cd mobile

# 1) 安装高德原生 Expo 插件包（建议与当前 Expo SDK ~52 兼容的版本）
npx expo install expo-gaode-map

# 2) 配置本地环境变量（Windows PowerShell 示例）
$env:EXPO_PUBLIC_AMAP_ANDROID_KEY="你的_Android_高德_Key"
$env:EXPO_PUBLIC_AMAP_IOS_KEY="你的_iOS_高德_Key"
```

---

## 3. 生成原生工程（Prebuild）并执行 EAS Development Build

```bash
cd mobile

# 1) 生成 android/ 与 ios/ 原生工程并自动注入高德 Key 与权限声明
npx expo prebuild --clean

# 2) 登录 EAS 并构建支持原生高德 SDK 调试的 Development Client
npx eas login
npx eas build --platform android --profile development

# 若需构建预览版 / 正式版：
npx eas build --platform all --profile preview
npx eas build --platform all --profile production
```

---

## 4. 本地开发调试与类型检查

```bash
cd mobile

# 类型检查（未安装 expo-gaode-map 时也可零错误通过）
npm run typecheck

# 启动 Metro 服务连接已安装的 Development Client
npx expo start --dev-client
```
