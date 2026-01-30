export {};

declare global {
  interface Window {
    io?: (...args: any[]) => any;
    musicGame?: any;
    backgroundEnhancer?: any;
  }
}
