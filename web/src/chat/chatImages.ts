export const SETTINGS_SAVED_EVENT = "dat-settings-saved";
export const CHAT_IMAGE_LIMIT = 4;
export const CHAT_IMAGE_BYTES = 3 * 1024 * 1024;
export const CHAT_IMAGES_BYTES = 6 * 1024 * 1024;
const IMAGE_TYPES = ["image/png", "image/jpeg", "image/webp"] as const;
export const CHAT_IMAGE_ACCEPT = IMAGE_TYPES.join(",");
type ImageMime = typeof IMAGE_TYPES[number];

export type ChatImageInput = { mimeType: ImageMime; data: string };
export type ChatImageDraft = ChatImageInput & { id: string; name: string; bytes: number };
export type ChatImageTurn = { images: ChatImageInput[]; imageService: string };
export type ChatDraft = {
  text: string;
  resuming: boolean;
  scroll?: number;
  attachments?: ChatImageDraft[];
  imageService?: string;
};

export function attachImageURL(item: ChatImageInput) {
  return `data:${item.mimeType};base64,${item.data}`;
}

export async function readChatImage(file: File): Promise<ChatImageDraft> {
  const mimeType = IMAGE_TYPES.find(type => type === file.type);
  if (!mimeType) throw new Error("只支持静态 PNG、JPEG、WebP 图片");
  if (file.size > CHAT_IMAGE_BYTES) throw new Error("每张图片不得超过 3 MiB");
  const bitmap = await createImageBitmap(file).catch(() => null);
  if (!bitmap) throw new Error("这张图片无法打开，请重新选择");
  const { width, height } = bitmap;
  bitmap.close();
  if (width > 8192 || height > 8192 || width * height > 16_000_000) {
    throw new Error("图片分辨率过大，请缩小后再发送");
  }
  const url = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => typeof reader.result === "string" ? resolve(reader.result) : reject(new Error("无法读取图片"));
    reader.onerror = () => reject(new Error("无法读取图片"));
    reader.onabort = () => reject(new Error("图片读取已取消"));
    reader.readAsDataURL(file);
  });
  const prefix = `data:${mimeType};base64,`;
  if (!url.startsWith(prefix)) throw new Error("图片格式与实际文件不符");
  return {
    id: Array.from(crypto.getRandomValues(new Uint8Array(12)), n => n.toString(16).padStart(2, "0")).join(""),
    name: file.name || "剪贴板图片",
    mimeType, bytes: file.size, data: url.slice(prefix.length),
  };
}
