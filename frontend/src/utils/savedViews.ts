export interface SavedView<T> { name: string; value: T }

export function loadViews<T>(page: string): SavedView<T>[] {
  try {
    const raw = localStorage.getItem(`saved_views.${page}`);
    const arr = raw ? JSON.parse(raw) : [];
    return Array.isArray(arr) ? arr : [];
  } catch {
    return [];
  }
}

export function saveView<T>(page: string, name: string, value: T): SavedView<T>[] {
  const views = loadViews<T>(page).filter((v) => v.name !== name);
  views.unshift({ name, value });
  const trimmed = views.slice(0, 10);
  localStorage.setItem(`saved_views.${page}`, JSON.stringify(trimmed));
  return trimmed;
}

export function removeView<T>(page: string, name: string): SavedView<T>[] {
  const views = loadViews<T>(page).filter((v) => v.name !== name);
  localStorage.setItem(`saved_views.${page}`, JSON.stringify(views));
  return views;
}
