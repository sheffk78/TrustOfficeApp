// P2a regression — assistant "switch trust" card (ActionCard).
//
// The defect (ActionCard.js:660 at base 08f4bfcb): the switch_trust card's
// approve button called ONLY setActiveTrust(targetId). That moved the
// sidebar's label to the new trust while every page kept rendering the
// previous one — a silent record-integrity failure (a document could file
// under the wrong trust).
//
// Fix: the card now calls the canonical switchActiveTrust(targetId), which
// writes BOTH selectedTrust and activeTrustId in one call. These tests mount
// the REAL ActionCard with a mocked context value and prove the approve click
// routes through the canonical switch.
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom';
import ActionCard from '../ActionCard';
import { AuthContext } from '@/context/AuthContext';

jest.mock('react-router-dom', () => ({
  Link: ({ children, to }) => <a href={to}>{children}</a>,
}));
jest.mock('../FundingFlowCard', () => () => null);

const SWITCH_CARD = {
  id: 'card_switch_1',
  type: 'switch_trust',
  status: 'pending',
  title: 'Switch active trust',
  description: 'Work in the children\'s trust',
  data: { target_trust_id: 'trust_children', target_trust_name: "Williams Children's Trust" },
};

function renderWithAuth(authValue, card = SWITCH_CARD) {
  return render(
    <AuthContext.Provider value={authValue}>
      <ActionCard card={card} onApprove={jest.fn()} />
    </AuthContext.Provider>
  );
}

const approveButton = () => screen.getByRole('button', { name: /switch to/i });

beforeEach(() => { jest.clearAllMocks(); });

describe('ActionCard switch_trust — uses the canonical two-state switch', () => {
  test('approve invokes switchActiveTrust with the target trust id (regression for base line 660)', () => {
    const switchActiveTrust = jest.fn();
    renderWithAuth({ switchActiveTrust, setActiveTrust: jest.fn(), setSelectedTrust: jest.fn() });

    fireEvent.click(approveButton());

    expect(switchActiveTrust).toHaveBeenCalledTimes(1);
    expect(switchActiveTrust).toHaveBeenCalledWith('trust_children');
  });

  test('the one-sided setActiveTrust is NOT the writer performing the switch', () => {
    // If this ever becomes the only call again, the bug is back: the sidebar
    // would relabel while every page still rendered the previous trust.
    const switchActiveTrust = jest.fn();
    const setActiveTrust = jest.fn();
    renderWithAuth({ switchActiveTrust, setActiveTrust, setSelectedTrust: jest.fn() });

    fireEvent.click(approveButton());

    expect(setActiveTrust).not.toHaveBeenCalled();
    expect(switchActiveTrust).toHaveBeenCalledWith('trust_children');
  });

  test('shows the inline receipt naming the trust now being worked in', () => {
    renderWithAuth({ switchActiveTrust: jest.fn(), setActiveTrust: jest.fn() });
    fireEvent.click(approveButton());
    expect(screen.getByText(/Now working in Williams Children's Trust\./)).toBeInTheDocument();
  });

  test('reads target id from card.payload when card.data is absent', () => {
    const switchActiveTrust = jest.fn();
    renderWithAuth(
      { switchActiveTrust, setActiveTrust: jest.fn() },
      { ...SWITCH_CARD, data: undefined, payload: { target_trust_id: 'trust_children', target_trust_name: "Williams Children's Trust" } }
    );
    fireEvent.click(approveButton());
    expect(switchActiveTrust).toHaveBeenCalledWith('trust_children');
  });

  test('does nothing when the card carries no target trust id', () => {
    const switchActiveTrust = jest.fn();
    renderWithAuth({ switchActiveTrust, setActiveTrust: jest.fn() }, { ...SWITCH_CARD, data: {}, payload: {} });
    fireEvent.click(approveButton());
    expect(switchActiveTrust).not.toHaveBeenCalled();
  });
});
