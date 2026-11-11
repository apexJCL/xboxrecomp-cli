package screens

import (
	"fyne.io/fyne/v2"
	"fyne.io/fyne/v2/container"
	"fyne.io/fyne/v2/theme"
	"fyne.io/fyne/v2/widget"
)

// dropZone is Your game's target (D6): where a disc image or a folder
// can be dropped, with the two pickers for a player who would rather
// browse. Fyne strokes solid lines only, so the board's dashed frame is
// a solid ring in the input border's colour. Fyne delivers drops to the
// window, not to a widget: the window's handler calls dropped while Your
// game shows, and the tests call it directly.
type dropZone struct {
	*panel
	buttons *fyne.Container
	onDrop  func(path string)
}

func newDropZone(title, sub string, buttons []fyne.CanvasObject, onDrop func(string)) *dropZone {
	icon := widget.NewIcon(theme.NewPrimaryThemedResource(theme.UploadIcon()))
	z := &dropZone{buttons: container.NewHBox(buttons...), onDrop: onDrop}
	words := container.NewVBox(heading(title, sizeCardTitle), smallText(sub, ""))
	body := container.NewBorder(nil, nil, container.NewCenter(container.NewGridWrap(fyne.NewSquareSize(32), icon)), nil,
		container.NewVBox(words, z.buttons))
	z.panel = basePanel(body, colorDrop, theme.ColorNameInputBorder)
	z.ExtendBaseWidget(z)
	z.padX, z.padY = 18, 16
	return z
}

// dropped takes the first dropped item that is a file on this computer.
func (z *dropZone) dropped(items []fyne.URI) {
	for _, u := range items {
		if u.Scheme() == "file" && z.onDrop != nil {
			z.onDrop(u.Path())
			return
		}
	}
}
