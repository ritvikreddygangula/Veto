// A pill that slides to the chosen item, with a soft spring: the nav island and the segmented tabs.
// The box holds a .glide span; the CSS reads --x, --y, --w, --h and --o from the box.
// Without this script the chosen item keeps its own background, so nothing depends on it.

export interface Glide {
  /** Where the pill rests when nothing is hovered. */
  rest(el: HTMLElement | null): void;
  /** Move the pill without changing where it rests. */
  show(el: HTMLElement | null): void;
}

export function glide(box: HTMLElement, first: HTMLElement | null): Glide {
  let resting = first;
  const put = (el: HTMLElement | null) => {
    if (!el) return box.style.setProperty('--o', '0');
    box.style.setProperty('--x', `${el.offsetLeft}px`);
    box.style.setProperty('--y', `${el.offsetTop}px`);
    box.style.setProperty('--w', `${el.offsetWidth}px`);
    box.style.setProperty('--h', `${el.offsetHeight}px`);
    box.style.setProperty('--o', '1');
  };
  // The first placement, and any after a resize, land without sliding.
  const settle = () => {
    box.classList.add('glide-still');
    put(resting);
    requestAnimationFrame(() => requestAnimationFrame(() => box.classList.remove('glide-still')));
  };
  box.classList.add('is-gliding');
  settle();
  document.fonts?.ready.then(settle);
  new ResizeObserver(settle).observe(box);
  return {
    rest(el) {
      resting = el;
      put(el);
    },
    show: put,
  };
}

/** The header's island: the pill follows the pointer, and rests on the section being read. */
export function island() {
  const nav = document.querySelector<HTMLElement>('[data-glide-nav]');
  if (!nav) return;
  const links = [...nav.querySelectorAll<HTMLAnchorElement>('a')];
  let resting: HTMLElement | null = links.find((a) => a.getAttribute('aria-current') === 'page') ?? null;
  const g = glide(nav, resting);
  let hovered: HTMLElement | null = null;
  links.forEach((a) => {
    a.addEventListener('pointerenter', () => g.show((hovered = a)));
    a.addEventListener('focus', () => g.show(a));
  });
  nav.addEventListener('pointerleave', () => ((hovered = null), g.rest(resting)));
  nav.addEventListener('focusout', (e) => !nav.contains(e.relatedTarget as Node) && g.rest(resting));

  // On the home page, the link for the section in the middle of the screen is the resting place.
  const here = links.filter((a) => a.hash && a.pathname === location.pathname);
  const sections = here.map((a) => document.getElementById(a.hash.slice(1))).filter((s): s is HTMLElement => !!s);
  const seen = new Set<Element>();
  const watch = new IntersectionObserver(
    (entries) => {
      entries.forEach((e) => (e.isIntersecting ? seen.add(e.target) : seen.delete(e.target)));
      const s = sections.find((x) => seen.has(x));
      resting = s ? here.find((a) => a.hash === `#${s.id}`)! : null;
      links.forEach((a) => a.classList.toggle('is-here', a === resting));
      if (!hovered) g.rest(resting);
    },
    { rootMargin: '-45% 0px -50% 0px' },
  );
  sections.forEach((s) => watch.observe(s));
}
