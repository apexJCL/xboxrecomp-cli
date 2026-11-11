package screens

import (
	"fyne.io/fyne/v2"
	"fyne.io/fyne/v2/container"
	"fyne.io/fyne/v2/layout"
	"fyne.io/fyne/v2/theme"
)

// stepper is the row under the header (D4): one segment and one name per
// step of the chosen path, the reached segments in the primary (the bar
// is the segmented thinBar), the current name bold, the steps passed in
// the ink and the ones to come quiet. The names carry the place for a
// player who cannot tell the fills apart.
type stepper struct {
	bar    *thinBar
	labels *fyne.Container
	obj    *fyne.Container
	names  []string
	cur    int
}

func newStepper() *stepper {
	s := &stepper{bar: newThinBar(1), labels: container.NewGridWithColumns(1)}
	s.bar.Height = 4
	s.obj = container.NewVBox(s.bar, s.labels)
	return s
}

// set shows the steps with cur (from 0) the current one; a cur past the
// end, or below 0, is no step reached.
func (s *stepper) set(names []string, cur int) {
	s.names, s.cur = names, cur
	n := max(len(names), 1)
	s.bar.Segments = n
	s.bar.SetValue(float64(cur+1) / float64(n))
	objs := make([]fyne.CanvasObject, len(names))
	for i, name := range names {
		style := fyne.TextStyle{Bold: i == cur}
		q := newQuiet(sizeSmall, fyne.TextAlignLeading, style)
		q.Truncation = fyne.TextTruncateEllipsis
		q.SetText(name)
		if i <= cur {
			q.SetColor(theme.ColorNameForeground)
		}
		objs[i] = q
	}
	s.labels.Layout = layout.NewGridLayoutWithColumns(n)
	s.labels.Objects = objs
	s.labels.Refresh()
}

// label is step i's name as shown, for the tests.
func (s *stepper) label(i int) *quietText { return s.labels.Objects[i].(*quietText) }
