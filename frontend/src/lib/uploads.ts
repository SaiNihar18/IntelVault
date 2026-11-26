/** Client-side mirror of the backend upload rules, for instant feedback. */

export const MAX_UPLOAD_MB = 25;

export const ACCEPTED_EXTENSIONS = [
  ".pdf",
  ".txt",
  ".md",
  ".csv",
  ".json",
  ".py",
  ".log",
  ".png",
  ".jpg",
  ".jpeg",
  ".webp",
] as const;

export const ACCEPT_ATTRIBUTE = ACCEPTED_EXTENSIONS.join(",");

/** Returns an error message, or null if the file may be uploaded. */
export function validateUpload(file: File): string | null {
  const dot = file.name.lastIndexOf(".");
  const ext = dot >= 0 ? file.name.slice(dot).toLowerCase() : "";
  if (!(ACCEPTED_EXTENSIONS as readonly string[]).includes(ext)) {
    return `${file.name}: unsupported file type`;
  }
  if (file.size === 0) {
    return `${file.name}: file is empty`;
  }
  if (file.size > MAX_UPLOAD_MB * 1024 * 1024) {
    return `${file.name}: larger than ${MAX_UPLOAD_MB} MB`;
  }
  return null;
}
