/**
 * 网络工具库 - 重试机制 + 网络状态监测
 */

// 网络状态类型
export type NetworkStatus = 'online' | 'offline' | 'slow';

// 网络状态监听器
class NetworkMonitor {
  private listeners: Set<(status: NetworkStatus) => void> = new Set();
  private status: NetworkStatus = 'online';

  constructor() {
    if (typeof window !== 'undefined') {
      this.status = navigator.onLine ? 'online' : 'offline';
      
      window.addEventListener('online', () => this.setStatus('online'));
      window.addEventListener('offline', () => this.setStatus('offline'));
    }
  }

  private setStatus(status: NetworkStatus) {
    this.status = status;
    this.listeners.forEach(listener => listener(status));
  }

  getStatus(): NetworkStatus {
    return this.status;
  }

  isOnline(): boolean {
    return this.status === 'online';
  }

  onChange(listener: (status: NetworkStatus) => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }
}

export const networkMonitor = new NetworkMonitor();

// 重试配置
export interface RetryConfig {
  maxRetries: number;
  baseDelay: number;
  maxDelay: number;
  retryOnStatus?: number[];
}

const DEFAULT_RETRY_CONFIG: RetryConfig = {
  maxRetries: 3,
  baseDelay: 1000,
  maxDelay: 10000,
  retryOnStatus: [502, 503, 504, 408, 429],
};

// 延迟函数
function delay(ms: number): Promise<void> {
  return new Promise(resolve => setTimeout(resolve, ms));
}

// 计算指数退避延迟
function getRetryDelay(attempt: number, config: RetryConfig): number {
  const exponential = config.baseDelay * Math.pow(2, attempt);
  return Math.min(exponential, config.maxDelay);
}

// 检查是否应该重试
function shouldRetry(error: unknown, attempt: number, config: RetryConfig): boolean {
  if (attempt >= config.maxRetries) return false;
  
  // 网络错误（无响应）
  if (error instanceof TypeError && error.message.includes('fetch')) {
    return true;
  }
  
  // HTTP 状态码错误
  if (error instanceof Response) {
    return config.retryOnStatus?.includes(error.status) ?? false;
  }
  
  return false;
}

/**
 * 带重试的 fetch 封装
 */
export async function fetchWithRetry<T>(
  url: string,
  options: RequestInit = {},
  config: Partial<RetryConfig> = {}
): Promise<T> {
  const cfg = { ...DEFAULT_RETRY_CONFIG, ...config };
  let lastError: unknown;

  for (let attempt = 0; attempt <= cfg.maxRetries; attempt++) {
    try {
      const response = await fetch(url, options);
      
      if (!response.ok) {
        const error = new Error(`HTTP ${response.status}: ${await response.text()}`);
        (error as any).response = response;
        
        if (shouldRetry(response, attempt, cfg)) {
          lastError = error;
          await delay(getRetryDelay(attempt, cfg));
          continue;
        }
        
        throw error;
      }
      
      return await response.json();
    } catch (error) {
      lastError = error;
      
      if (shouldRetry(error, attempt, cfg)) {
        await delay(getRetryDelay(attempt, cfg));
        continue;
      }
      
      throw error;
    }
  }

  throw lastError;
}

/**
 * 检查后端服务是否可用
 */
export async function checkBackendHealth(timeout = 5000): Promise<boolean> {
  try {
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), timeout);
    
    const response = await fetch('/api/health', {
      signal: controller.signal,
    });
    
    clearTimeout(timeoutId);
    return response.ok;
  } catch {
    return false;
  }
}
