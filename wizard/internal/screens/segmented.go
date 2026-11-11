package screens

import (
	"fyne.io/fyne/v2"
	"fyne.io/fyne/v2/container"
	"fyne.io/fyne/v2/layout"
	"fyne.io/fyne/v2/widget"
)

// segmented is a row of exclusive choices in one rounded box (the Device
// page's platform switch, the p2 design's D2). Fyne has none, and its
// horizontal RadioGroup draws circles: each segment is a button, the
// chosen one filled in the primary with its glyph, the others quiet.
// The board fills it in the moving-on blue, but that blue is only for
// the buttons that move the player on (the user's rule): a switch is a
// control.
type segmented struct {
	keys     []string
	buttons  map[string]*widget.Button
	off      map[string]bool
	selected string
	row      *fyne.Container
	obj      fyne.CanvasObject
	picked   func(key string)
}

func newSegmented(keys, labels []string, icons []fyne.Resource, picked func(key string)) *segmented {
	s := &segmented{keys: keys, buttons: map[string]*widget.Button{}, off: map[string]bool{}, picked: picked}
	for i, k := range keys {
		b := widget.NewButtonWithIcon(labels[i], icons[i], func() { s.tap(k) })
		s.buttons[k] = b
	}
	s.row = container.New(layout.NewCustomPaddedHBoxLayout(4))
	p := newPanel(s.row, colorCard, colorRing)
	p.padX, p.padY = 4, 4
	s.obj = p
	s.draw()
	return s
}

// tap is a segment's button: a new choice is set and told; the chosen
// one again does nothing.
func (s *segmented) tap(k string) {
	if k == s.selected || s.off[k] {
		return
	}
	s.setSelected(k)
	if s.picked != nil {
		s.picked(k)
	}
}

// setSelected chooses k without telling picked.
func (s *segmented) setSelected(k string) {
	if s.selected != k {
		s.selected = k
		s.draw()
	}
}

// setDisabled turns one segment off or on; a disabled one takes no taps.
func (s *segmented) setDisabled(k string, off bool) {
	if s.off[k] == off {
		return
	}
	s.off[k] = off
	if b := s.buttons[k]; off {
		b.Disable()
	} else {
		b.Enable()
	}
}

func (s *segmented) draw() {
	objs := make([]fyne.CanvasObject, 0, len(s.keys))
	for _, k := range s.keys {
		b := s.buttons[k]
		if k == s.selected {
			b.Importance = widget.HighImportance
			objs = append(objs, b)
		} else {
			b.Importance = widget.LowImportance
			objs = append(objs, b)
		}
		b.Refresh()
	}
	s.row.Objects = objs
	s.row.Refresh()
}
