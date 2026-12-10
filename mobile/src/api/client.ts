import AsyncStorage from "@react-native-async-storage/async-storage";
import * as SecureStore from "expo-secure-store";

const ACCESS_TOKEN_KEY = "worldmark_access_token";
const REFRESH_TOKEN_KEY = "worldmark_refresh_token";
const API_URL_KEY = "worldmark_api_base_url";
const OFFLINE_PACK_PREFIX = "worldmark_offline_pack_";

let cachedBaseUrl: string | null = null;

export async function getApiBaseUrl(): Promise<string> {
  if (cachedBaseUrl) return cachedBaseUrl;
  const saved = await AsyncStorage.getItem(API_URL_KEY);
  if (saved) {
    cachedBaseUrl = saved.replace(/\/+$/, "");
    return cachedBaseUrl;
  }
  cachedBaseUrl = "http://127.0.0.1:8000";
  return cachedBaseUrl;
}

export async function setApiBaseUrl(url: string): Promise<void> {
  const clean = url.trim().replace(/\/+$/, "");
  cachedBaseUrl = clean;
  await AsyncStorage.setItem(API_URL_KEY, clean);
}

export async function saveTokens(accessToken: string, refreshToken?: string): Promise<void> {
  await SecureStore.setItemAsync(ACCESS_TOKEN_KEY, accessToken);
  if (refreshToken) {
    await SecureStore.setItemAsync(REFRESH_TOKEN_KEY, refreshToken);
  }
}

export async function clearTokens(): Promise<void> {
  await SecureStore.deleteItemAsync(ACCESS_TOKEN_KEY);
  await SecureStore.deleteItemAsync(REFRESH_TOKEN_KEY);
}

export async function getAccessToken(): Promise<string | null> {
  return SecureStore.getItemAsync(ACCESS_TOKEN_KEY);
}

async function tryRefreshToken(baseUrl: string): Promise<string | null> {
  const refreshToken = await SecureStore.getItemAsync(REFRESH_TOKEN_KEY);
  if (!refreshToken) return null;
  const resp = await fetch(`${baseUrl}/api/v1/auth/refresh`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: refreshToken }),
  });
  if (!resp.ok) {
    await clearTokens();
    return null;
  }
  const data = await resp.json();
  if (data.token) {
    await saveTokens(data.token, data.refresh_token);
    return data.token;
  }
  return null;
}

export async function apiRequest<T>(
  path: string,
  options: { method?: string; body?: unknown; auth?: boolean } = {}
): Promise<T> {
  const baseUrl = await getApiBaseUrl();
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (options.auth !== false) {
    const token = await getAccessToken();
    if (token) headers.Authorization = `Bearer ${token}`;
  }
  const doFetch = () =>
    fetch(`${baseUrl}${path}`, {
      method: options.method || "GET",
      headers,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    });

  let resp = await doFetch();
  if (resp.status === 401 && options.auth !== false) {
    const renewed = await tryRefreshToken(baseUrl);
    if (renewed) {
      headers.Authorization = `Bearer ${renewed}`;
      resp = await doFetch();
    }
  }
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const detail = data?.detail;
    const msg = typeof detail === "string" ? detail : detail?.message || `请求失败（${resp.status}）`;
    throw new Error(msg);
  }
  return data as T;
}

export async function saveOfflinePack(itineraryId: number, pack: unknown): Promise<void> {
  await AsyncStorage.setItem(`${OFFLINE_PACK_PREFIX}${itineraryId}`, JSON.stringify(pack));
}

export async function loadOfflinePack<T>(itineraryId: number): Promise<T | null> {
  const raw = await AsyncStorage.getItem(`${OFFLINE_PACK_PREFIX}${itineraryId}`);
  return raw ? (JSON.parse(raw) as T) : null;
}
