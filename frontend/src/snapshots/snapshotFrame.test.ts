import { describe, expect, it } from 'vitest'
import {
  cropSvg,
  displayScale,
  drawingPlacement,
  fitZoom,
  frameRegion,
  imageSize,
  initialFrame,
  pan,
  parseViewBox,
  presetFrame,
  resize,
  zoomBy,
} from './snapshotFrame'
import type { Frame, FrameLimits } from './snapshotFrame'

// Ticket 713ea657 : le cadre d'un cliché. Les coordonnées sont celles du dessin exporté par le
// composant (le `viewBox` de son SVG, relevé dans un vrai navigateur : urban-archimate rend
// `viewBox="80 80 460 295"` pour des nœuds entre 100 et 520, marge comprise).

const LIMITS: FrameLimits = { min: 100, max: 2400, zoomMin: 0.05, zoomMax: 20 }
const DRAWING =
  '<?xml version="1.0" encoding="UTF-8"?>\n' +
  '<svg xmlns="http://www.w3.org/2000/svg" version="1.1" width="460" height="295" viewBox="80 80 460 295">' +
  '<rect x="80" y="80" width="460" height="295" fill="#ffffff"/><g><rect x="100" y="100" width="120" height="55"/></g></svg>'

describe('le cadre', () => {
  it('lit le viewBox du dessin', () => {
    expect(parseViewBox(DRAWING)).toEqual({ x: 80, y: 80, width: 460, height: 295 })
    expect(parseViewBox('<svg xmlns="http://www.w3.org/2000/svg"/>')).toBeNull()
    expect(parseViewBox('pas du xml')).toBeNull()
  })

  it('une taille proposée centre sur le centre de gravité du dessin, sans toucher au zoom', () => {
    const box = { x: 80, y: 80, width: 460, height: 295 }
    const start: Frame = { cx: 0, cy: 0, zoom: 1.5, width: 300, height: 200 }
    expect(presetFrame(start, box, { width: 1200, height: 800 })).toEqual({
      cx: 310,
      cy: 227.5,
      zoom: 1.5,
      width: 1200,
      height: 800,
    })
  })

  it('à l’ouverture, le cadre de la première taille montre tout le dessin, jamais agrandi', () => {
    const small = { x: 0, y: 0, width: 400, height: 300 }
    expect(initialFrame(small, { width: 800, height: 600 }, LIMITS)).toEqual({ cx: 200, cy: 150, zoom: 1, width: 800, height: 600 })
    const large = { x: 0, y: 0, width: 3200, height: 1000 }
    expect(fitZoom(large, { width: 800, height: 600 }, LIMITS)).toBe(0.25)
  })

  it('la zone du cadre, dans les coordonnées du dessin', () => {
    expect(frameRegion({ cx: 310, cy: 227.5, zoom: 2, width: 600, height: 400 })).toEqual({
      x: 160,
      y: 127.5,
      width: 300,
      height: 200,
    })
  })

  it('l’image fait deux fois le cadre (600x400 donne 1200x800)', () => {
    expect(imageSize({ width: 600, height: 400 }, 2)).toEqual({ width: 1200, height: 800 })
  })

  it('déplacer, zoomer et redimensionner', () => {
    const frame: Frame = { cx: 100, cy: 100, zoom: 2, width: 600, height: 400 }
    // Glisser le dessin de 40 px vers la droite (affiché à l'échelle 0,5) : le centre recule.
    expect(pan(frame, 40, -20, 0.5)).toEqual({ ...frame, cx: 60, cy: 120 })
    expect(zoomBy(frame, 100, LIMITS).zoom).toBe(20)
    expect(zoomBy(frame, 0.5, LIMITS).zoom).toBe(1)
    // Un bord tiré de 50 px à l'écran (échelle 0,5) : le cadre grandit de 2x100 autour du centre.
    expect(resize(frame, 'right', 50, 0, 0.5, LIMITS)).toEqual({ ...frame, width: 800 })
    expect(resize(frame, 'left', 50, 0, 0.5, LIMITS)).toEqual({ ...frame, width: 400 })
    expect(resize(frame, 'bottom', 0, -1000, 0.5, LIMITS)).toEqual({ ...frame, height: 100 })
    expect(resize(frame, 'top-left', -5000, -5000, 1, LIMITS)).toEqual({ ...frame, width: 2400, height: 2400 })
  })

  it('l’échelle d’affichage réduit un cadre plus grand que la scène, jamais n’agrandit', () => {
    expect(displayScale({ width: 400, height: 300 }, { width: 1000, height: 700 }, 20)).toBe(1)
    expect(displayScale({ width: 1600, height: 900 }, { width: 840, height: 640 }, 20)).toBe(0.5)
  })

  it('place le dessin sous le cadre centré dans la scène', () => {
    const box = { x: 80, y: 80, width: 460, height: 295 }
    const frame: Frame = { cx: 310, cy: 227.5, zoom: 1, width: 600, height: 400 }
    expect(drawingPlacement(box, frame, 0.5, { width: 1000, height: 600 })).toEqual({
      left: 500 - 115,
      top: 300 - 73.75,
      width: 230,
      height: 147.5,
    })
  })
})

describe('le SVG du cliché', () => {
  it('garde exactement la zone du cadre, au double de sa taille, sur fond blanc', () => {
    const text = cropSvg(DRAWING, { cx: 160, cy: 127.5, zoom: 2, width: 200, height: 100 }, 2)
    const svg = new DOMParser().parseFromString(text, 'image/svg+xml').documentElement
    expect(svg.getAttribute('viewBox')).toBe('110 102.5 100 50')
    expect(svg.getAttribute('width')).toBe('400')
    expect(svg.getAttribute('height')).toBe('200')
    const background = svg.firstElementChild!
    expect(background.localName).toBe('rect')
    expect(['x', 'y', 'width', 'height', 'fill'].map((a) => background.getAttribute(a))).toEqual(['110', '102.5', '100', '50', '#ffffff'])
    // Le dessin du composant est gardé tel quel, derrière le fond.
    expect(svg.querySelectorAll('rect')).toHaveLength(3)
  })

  it('refuse ce qui n’est pas un SVG', () => {
    expect(() => cropSvg('<html/>', { cx: 0, cy: 0, zoom: 1, width: 100, height: 100 }, 2)).toThrow()
  })
})
