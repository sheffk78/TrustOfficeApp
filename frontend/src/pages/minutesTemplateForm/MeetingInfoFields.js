/**
 * MeetingInfoFields — common "Meeting Information" card used by every template.
 * Extracted from MinutesTemplateFormPage to reduce the main component's CCN.
 *
 * Props:
 *  - formData, setFormData
 *  - templateType (controls whether the time field is shown)
 *  - trustees_present handlers: onAddTrustee, onRemoveTrustee, onTrusteeChange
 */
import { Label } from '@/components/ui/label';
import { Input } from '@/components/ui/input';
import { Button } from '@/components/ui/button';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Plus, Trash2 } from 'lucide-react';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@/components/ui/alert-dialog';
import { useLegalFacts } from '@/hooks/useLegalFacts';
import { ConfirmChip } from '@/components/ConfirmChip';
import { useAuth } from '@/context/AuthContext';

export const MeetingInfoFields = ({
  formData,
  setFormData,
  templateType,
  trusteesPresent,
  onAddTrustee,
  onRemoveTrustee,
  onTrusteeChange,
  trustEntityLoading,
}) => {
  const showMeetingTime = templateType !== 'initial_trustee_meeting';
  const isInPerson = formData.meeting_type === 'in_person';
  const canRemoveTrustee = trusteesPresent.length > 1;

  return (
    <div className="card-trust corner-mark p-6">
      <h2 className="font-serif text-xl text-navy mb-4 pb-2 border-b border-navy/20">Meeting Information</h2>
      <div className="grid lg:grid-cols-1 xl:grid-cols-2 gap-4">
        <div>
          <Label className="label-trust">Minute Number</Label>
          <Input
            value={formData.minute_number}
            onChange={(e) => setFormData({ ...formData, minute_number: e.target.value })}
            className="mt-1 input-trust"
            placeholder="Auto-numbered if left blank"
          />
        </div>
        <div>
          <Label className="label-trust">Meeting Date</Label>
          <Input
            type="date"
            value={formData.meeting_date}
            onChange={(e) => setFormData({ ...formData, meeting_date: e.target.value })}
            className="mt-1 input-trust"
          />
        </div>
        {showMeetingTime && (
          <div>
            <Label className="label-trust">Meeting Time</Label>
            <Input
              type="time"
              value={formData.meeting_time}
              onChange={(e) => setFormData({ ...formData, meeting_time: e.target.value })}
              className="mt-1 input-trust"
            />
          </div>
        )}
        <div>
          <Label className="label-trust">Meeting Type</Label>
          <Select value={formData.meeting_type} onValueChange={(v) => setFormData({ ...formData, meeting_type: v })}>
            <SelectTrigger className="mt-1 h-10">
              <SelectValue placeholder="Select how the trustees acted" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="unanimous_written_consent">Unanimous Written Consent</SelectItem>
              <SelectItem value="in_person">In Person</SelectItem>
              <SelectItem value="video_conference">Video/Phone Conference</SelectItem>
            </SelectContent>
          </Select>
          {!formData.meeting_type && (
            <p className="text-xs text-amber-700 mt-1">
              Not recorded. The document will not state how the trustees acted until
              this is chosen.
            </p>
          )}
        </div>
        {isInPerson && (
          <div className="md:col-span-2">
            <Label className="label-trust">Meeting Location</Label>
            <Input
              value={formData.meeting_location}
              onChange={(e) => setFormData({ ...formData, meeting_location: e.target.value })}
              className="mt-1 input-trust"
              placeholder="123 Main Street, City, State"
            />
          </div>
        )}
        <div className="md:col-span-2">
          <Label className="label-trust">Trust Formation Date</Label>
          <TrustFormationDateChip formData={formData} setFormData={setFormData} />
          <Input
            type="date"
            value={formData.trust_formation_date}
            onChange={(e) => setFormData({ ...formData, trust_formation_date: e.target.value })}
            className="mt-1 input-trust"
            disabled={trustEntityLoading}
          />
          {trustEntityLoading && (
            <p className="text-xs text-muted-foreground mt-1">Loading trust data…</p>
          )}
        </div>
      </div>

      {/* Trustees Present */}
      <div className="mt-6">
        <div className="flex items-center justify-between mb-2">
          <Label className="label-trust">Trustees Present</Label>
          <Button type="button" variant="ghost" size="sm" onClick={onAddTrustee}>
            <Plus className="w-4 h-4 mr-1" />
            Add Trustee
          </Button>
        </div>
        <div className="space-y-2">
          {trusteesPresent.map((trustee, index) => {
            const attendeeName = trustee.trim() || 'this attendee';
            return (
              <div key={index} className="flex flex-wrap gap-2 sm:flex-nowrap">
                <Input
                  aria-label={`Trustee ${index + 1} name`}
                  value={trustee}
                  onChange={(e) => onTrusteeChange(index, e.target.value)}
                  className="input-trust"
                  placeholder="Trustee name"
                />
                {canRemoveTrustee && (
                  <AlertDialog>
                    <AlertDialogTrigger asChild>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="min-h-11 shrink-0 px-3 text-muted-foreground hover:text-red-600 hover:bg-red-50"
                        aria-label={`Remove ${attendeeName} from attendees`}
                      >
                        <Trash2 className="w-4 h-4" aria-hidden="true" />
                        <span className="sm:hidden">Remove</span>
                      </Button>
                    </AlertDialogTrigger>
                    <AlertDialogContent className="border-navy/20 bg-background">
                      <AlertDialogHeader>
                        <AlertDialogTitle className="font-serif text-navy">
                          Remove {attendeeName} from attendees?
                        </AlertDialogTitle>
                        <AlertDialogDescription>
                          This removes {attendeeName} from this meeting's attendee list only. Their trust membership, roles, and settings are unchanged.
                        </AlertDialogDescription>
                      </AlertDialogHeader>
                      <AlertDialogFooter>
                        <AlertDialogCancel>Keep attendee</AlertDialogCancel>
                        <AlertDialogAction
                          className="bg-error text-white hover:bg-error/90"
                          onClick={() => onRemoveTrustee(index)}
                        >
                          Remove from this meeting
                        </AlertDialogAction>
                      </AlertDialogFooter>
                    </AlertDialogContent>
                  </AlertDialog>
                )}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
};

/** Sub-component: renders a ConfirmChip above the Trust Formation Date field
 *  when formation_date is unconfirmed (endpoint 404 → current behavior unchanged). */
function TrustFormationDateChip({ formData, setFormData }) {
  const { selectedTrust } = useAuth();
  const { getFact, confirmFact, rejectFact } = useLegalFacts(selectedTrust?.trust_id);
  const fact = getFact('formation_date');

  if (!fact || fact.status !== 'suggested') return null;

  return (
    <div className="mb-2">
      <ConfirmChip
        fact={fact}
        onConfirm={async () => {
          await confirmFact('formation_date');
          if (fact.suggested_value) {
            const isoDate = String(fact.suggested_value).slice(0, 10);
            setFormData((prev) => ({ ...prev, trust_formation_date: isoDate }));
          }
        }}
        onReject={() => rejectFact('formation_date')}
        compact
      />
    </div>
  );
}