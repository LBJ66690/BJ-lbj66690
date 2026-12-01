export const place = (name, label, placeholder) => ({ name, label, placeholder, type: "text" });
export const date = (name, label) => ({ name, label, type: "date" });
export const count = (name, label, min, max, value) => ({ name, label, type: "number", min, max, value });
export const choice = (name, label, options) => ({ name, label, options, type: "select" });

export function differentPlaces({ origin, destination }) {
  return origin === destination ? ["destination", "请选择与出发地不同的目的地。"] : null;
}
