// Where this person last worked, on this device. Only ids are kept: titles and customers stay on the server.
const key = (person: string) => `sqp-last-places-${person}`;

export interface Place {
  /** Questionnaire id. */
  id: string;
  question?: string;
}

export function lastPlaces(person: string): Place[] {
  try {
    const v: unknown = JSON.parse(localStorage.getItem(key(person)) ?? "[]");
    return Array.isArray(v) ? v.filter((x): x is Place => typeof x === "object" && !!x && typeof (x as Place).id === "string") : [];
  } catch {
    return [];
  }
}

export function rememberPlace(person: string, p: Place) {
  try {
    localStorage.setItem(key(person), JSON.stringify([p, ...lastPlaces(person).filter((x) => x.id !== p.id)].slice(0, 5)));
  } catch {
    // Private windows may refuse storage; nothing depends on it.
  }
}
