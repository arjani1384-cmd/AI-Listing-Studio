import React, { useEffect, useRef, useState } from 'react';

const SIZE = 800;
export const studioDefaults = { background: '#f5f4ef', margin: 10 };
const backgrounds = [
  ['#f5f4ef', 'کرم روشن'], ['#ffffff', 'سفید'], ['#e9edf0', 'خاکستری روشن'],
  ['#e6ede8', 'سبز روشن'], ['#252a30', 'زغالی'],
];

function drawStudio(canvas, subject, { background, margin }) {
  const context = canvas.getContext('2d');
  if (!context) throw new Error('Canvas unavailable');
  const scale = SIZE * (1 - 2 * margin / 100) / Math.max(subject.width, subject.height);
  const width = Math.max(1, Math.round(subject.width * scale));
  const height = Math.max(1, Math.round(subject.height * scale));
  context.fillStyle = background;
  context.fillRect(0, 0, SIZE, SIZE);
  context.imageSmoothingQuality = 'high';
  context.drawImage(subject, (SIZE - width) / 2, (SIZE - height) / 2, width, height);
}

function exportStudio(canvas) {
  return new Promise((resolve, reject) => {
    canvas.toBlob(blob => blob ? resolve(blob) : reject(new Error('PNG unavailable')), 'image/png');
  });
}

export async function composeStudio(cutout, settings) {
  const subject = await createImageBitmap(cutout);
  try {
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = SIZE;
    drawStudio(canvas, subject, settings);
    return await exportStudio(canvas);
  } finally {
    subject.close();
  }
}

export default function StudioAdjustments({ cutout, settings, onApply, onDismiss }) {
  const dialog = useRef(null);
  const canvas = useRef(null);
  const [values, setValues] = useState(settings);
  const [previewReady, setPreviewReady] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => { dialog.current.showModal(); }, []);
  useEffect(() => {
    let cancelled = false;
    setPreviewReady(false);
    createImageBitmap(cutout).then(subject => {
      try {
        if (!cancelled) {
          drawStudio(canvas.current, subject, values);
          setPreviewReady(true);
        }
      } finally {
        subject.close();
      }
    }).catch(() => { if (!cancelled) setError('ساخت پیش‌نمایش انجام نشد.'); });
    return () => { cancelled = true; };
  }, [cutout, values]);

  async function apply() {
    setSaving(true);
    setError('');
    try {
      onApply(await exportStudio(canvas.current), values);
      dialog.current?.close();
    } catch {
      setError('ذخیرهٔ تصویر انجام نشد.');
    } finally {
      setSaving(false);
    }
  }

  return <dialog ref={dialog} className="panel quota-dialog studio-adjustments" onClose={onDismiss}
    onCancel={event => { if (saving) event.preventDefault(); }} aria-labelledby="studio-adjustments-title">
    <h2 id="studio-adjustments-title">تنظیم تصویر استودیویی</h2>
    <canvas ref={canvas} width={SIZE} height={SIZE} role="img" aria-label="پیش‌نمایش تصویر استودیویی" />
    <fieldset disabled={saving}>
      <legend>رنگ پس‌زمینه</legend>
      <div className="studio-colors">
        {backgrounds.map(([color, label]) => <button key={color} type="button" className="studio-swatch"
          aria-pressed={values.background === color} aria-label={label} title={label}
          style={{ backgroundColor: color }} onClick={() => setValues({ ...values, background: color })} />)}
      </div>
    </fieldset>
    <label>حاشیه · {values.margin.toLocaleString('fa-IR')}٪
      <input type="range" min="4" max="25" value={values.margin} disabled={saving}
        onChange={event => setValues({ ...values, margin: Number(event.target.value) })} />
    </label>
    {error && <p className="error" role="alert">{error}</p>}
    <div className="quota-dialog-actions">
      <button type="button" className="button primary" disabled={!previewReady || saving} onClick={apply}>اعمال تنظیمات</button>
      <button type="button" className="button outline" disabled={saving} onClick={() => setValues(studioDefaults)}>پیش‌فرض</button>
      <button type="button" className="button plain" disabled={saving} onClick={() => dialog.current.close()}>انصراف</button>
    </div>
  </dialog>;
}
