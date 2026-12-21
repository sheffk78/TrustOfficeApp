import React from 'react';
import { render, screen, act, fireEvent, waitFor } from '@testing-library/react';
import FieldHelp, { FieldLabel } from '@/components/FieldHelp';

const helpProps = {
  fieldId: 'property-description',
  label: 'Property Description',
  explanation: 'Describe the property precisely enough that someone else could identify it.',
  example: 'Single-family residence at 123 Main St, Provo, UT',
  note: 'Include distinguishing details.',
  usedIn: 'Minutes and Schedule A',
};

const panelFor = () => document.querySelector('.field-help-panel');
const sleep = (ms) => act(() => new Promise((r) => setTimeout(r, ms)));

describe('FieldHelp', () => {
  test('renders a real button that cannot submit a form', () => {
    render(<FieldHelp {...helpProps} />);
    const btn = screen.getByRole('button', { name: 'Help for Property Description' });
    expect(btn).toHaveAttribute('type', 'button');
  });

  test('question-mark glyph is hidden from assistive tech', () => {
    render(<FieldHelp {...helpProps} />);
    const btn = screen.getByRole('button', { name: 'Help for Property Description' });
    expect(btn.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
  });

  test('hover does not open before 350ms, and does open after', async () => {
    render(<FieldHelp {...helpProps} />);
    const btn = screen.getByRole('button', { name: 'Help for Property Description' });

    fireEvent.pointerEnter(btn, { pointerType: 'mouse' });
    await sleep(200);
    expect(panelFor()).toBeNull();

    await waitFor(() => expect(panelFor()).not.toBeNull(), { timeout: 1000 });
  });

  test('renders structured parts: explanation, example, note, used-in', async () => {
    render(<FieldHelp {...helpProps} />);
    fireEvent.click(screen.getByRole('button', { name: 'Help for Property Description' }));

    await waitFor(() => expect(panelFor()).not.toBeNull());
    expect(screen.getByText(helpProps.explanation)).toBeInTheDocument();
    expect(screen.getByText(helpProps.example)).toBeInTheDocument();
    expect(screen.getByText(helpProps.note)).toBeInTheDocument();
    expect(screen.getByText(/Minutes and Schedule A/)).toBeInTheDocument();
  });

  test('click pins the panel and it survives the 150ms hover-close window', async () => {
    // Regression guard: in the mockup the hover-close timer killed the pinned
    // panel 150ms after the click. Pinning must outlive that timer.
    render(<FieldHelp {...helpProps} />);
    const btn = screen.getByRole('button', { name: 'Help for Property Description' });

    fireEvent.click(btn);
    await waitFor(() => expect(panelFor()).not.toBeNull());

    await sleep(400);
    expect(panelFor()).not.toBeNull();
    expect(btn).toHaveAttribute('aria-expanded', 'true');
  });

  test('pinned panel closes when the trigger is clicked again', async () => {
    render(<FieldHelp {...helpProps} />);
    const btn = screen.getByRole('button', { name: 'Help for Property Description' });

    fireEvent.click(btn);
    await waitFor(() => expect(panelFor()).not.toBeNull());

    fireEvent.click(btn);
    await waitFor(() => expect(panelFor()).toBeNull(), { timeout: 1000 });
    expect(btn).toHaveAttribute('aria-expanded', 'false');
  });

  test('Escape closes help and does not bubble to a surrounding dialog', async () => {
    const onDialogKeyDown = jest.fn();
    render(
      <div onKeyDown={onDialogKeyDown}>
        <FieldHelp {...helpProps} />
      </div>
    );
    fireEvent.click(screen.getByRole('button', { name: 'Help for Property Description' }));
    await waitFor(() => expect(panelFor()).not.toBeNull());

    fireEvent.keyDown(panelFor(), { key: 'Escape' });
    await waitFor(() => expect(panelFor()).toBeNull(), { timeout: 1000 });
    expect(onDialogKeyDown).not.toHaveBeenCalled();
  });

  test('hover close waits 150ms so the pointer can move into the panel', async () => {
    render(<FieldHelp {...helpProps} />);
    const btn = screen.getByRole('button', { name: 'Help for Property Description' });

    fireEvent.pointerEnter(btn, { pointerType: 'mouse' });
    await waitFor(() => expect(panelFor()).not.toBeNull(), { timeout: 1000 });

    fireEvent.pointerLeave(btn, { pointerType: 'mouse' });
    await sleep(80);
    expect(panelFor()).not.toBeNull();

    await waitFor(() => expect(panelFor()).toBeNull(), { timeout: 1000 });
  });

  test('moving the pointer into the panel keeps it open', async () => {
    render(<FieldHelp {...helpProps} />);
    const btn = screen.getByRole('button', { name: 'Help for Property Description' });

    fireEvent.pointerEnter(btn, { pointerType: 'mouse' });
    await waitFor(() => expect(panelFor()).not.toBeNull(), { timeout: 1000 });

    fireEvent.pointerLeave(btn, { pointerType: 'mouse' });
    fireEvent.pointerEnter(panelFor(), { pointerType: 'mouse' });
    await sleep(400);
    expect(panelFor()).not.toBeNull();
  });

  test('touch tap opens immediately without waiting for the hover delay', async () => {
    render(<FieldHelp {...helpProps} />);
    const btn = screen.getByRole('button', { name: 'Help for Property Description' });

    fireEvent.pointerDown(btn, { pointerType: 'touch' });
    fireEvent.click(btn, { pointerType: 'touch' });
    await waitFor(() => expect(panelFor()).not.toBeNull(), { timeout: 500 });
  });

  test('error state keeps the trigger present and marked', () => {
    render(<FieldHelp {...helpProps} hasError />);
    const btn = screen.getByRole('button', { name: 'Help for Property Description' });
    expect(btn).toBeInTheDocument();
    expect(btn).toHaveClass('is-error');
  });

  test('FieldLabel renders the trigger beside the label, not inside it', () => {
    const { container } = render(
      <FieldLabel htmlFor="desc" help={helpProps}>
        Property Description
      </FieldLabel>
    );
    const label = container.querySelector('label');
    const btn = screen.getByRole('button', { name: 'Help for Property Description' });

    expect(label).not.toBeNull();
    expect(label.tagName).toBe('LABEL');
    expect(label).toHaveAttribute('for', 'desc');
    expect(label.textContent).toContain('Property Description');
    expect(label.contains(btn)).toBe(false);
  });

  test('opening one help panel closes another', async () => {
    render(
      <>
        <FieldHelp {...helpProps} />
        <FieldHelp
          fieldId="identifier"
          label="Identifier"
          explanation="Enter the identifying number."
        />
      </>
    );
    const first = screen.getByRole('button', { name: 'Help for Property Description' });
    const second = screen.getByRole('button', { name: 'Help for Identifier' });

    fireEvent.click(first);
    await waitFor(() => expect(screen.getByText(helpProps.explanation)).toBeInTheDocument());
    expect(first).toHaveAttribute('aria-expanded', 'true');

    fireEvent.click(second);
    await waitFor(() => expect(screen.getByText('Enter the identifying number.')).toBeInTheDocument());

    // The first panel must be closed. Radix keeps it mounted through its exit
    // animation, so assert on state rather than presence.
    await waitFor(() => expect(first).toHaveAttribute('aria-expanded', 'false'));
  });
});
