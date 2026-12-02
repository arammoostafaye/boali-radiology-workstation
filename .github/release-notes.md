# Boali Radiology Workstation — v1.5.12

نسخه کامل و نهایی پلتفرم هوش مصنوعی تصویربرداری بیمارستان بوعلی مریوان — استودیوی بازسازی سه‌بعدی سی‌تی اسکن کالیبره‌شده با پکس کوثر + موتورهای استنتاج بالینی واقعی + سیستم به‌روزرسانی هوشمند.

> **English:** Full-stack release of the Boali radiology AI platform (v1.5.12). **This version bundles EVERYTHING — the embedded Python 3.12 runtime, the Node.js 22 runtime, all 968 MB of model weights, every Python wheel (incl. torch 2.11 CPU, vtk 9.3.1), and a PREBUILT PRODUCTION web app (standalone `next build`). Extract and run: no Python, no Node.js, no internet, no compile step on the target machine.**

---

## 🆕 جدید در v1.5.12 — کالیبراسیون رسمی استودیوی ۳D با پکس کوثر بیمارستان بوعلی

- **تفکیک تیغ‌مانند مفاصل (Crisp Articular Joint Space):** برطرف شدن ماتی و ادغام سطوح مفصلی؛ حفرات مفصلی، غضروف‌ها و کورتکس استخوان‌های مچ پا، تالوس، پاشنه و زانو با شفافیت کامل تفکیک شدند.
- **پالت رنگ عاجی طبیعی استخوان (Natural Ivory Bone):** تطابق ۱۰۰٪ ترانسفر فانکشن رنگ و شفافیت با مانیتورهای تشخیصی پکس کوثر بیمارستان بوعلی.
- **نورپردازی استودیویی سه‌بعدی تشخیصی (Joint Accent Light):** اضافه شدن نور اختصاصی متمرکز بر حفرات مفصلی جهت عمق‌بخشی به سایه‌روشن آناتومیک.
- **حفظ حداکثر تیزی خام سی‌تی اسکن (Raw CT Sharpness):** حذف فیلتر مات‌کننده برای نمایان شدن جزئیات زیرمیلی‌متری کورتکس استخوان.
- **بهینه‌سازی سیستم آپدیت داخلی:** مقایسه سریع فایل‌ها و رفع توقف پنجره بررسی آپدیت.

---

## 🚀 شروع سریع در ویندوز

1. فایل **`Boali-Radiology-Workstation-v1.5.12-Windows-Portable.zip`** را از همین صفحه دانلود کنید (~۱.۲ گیگابایت).
2. آن را اکسترکت کنید.
3. در صورت اجرای نسخه قبلی، روی **`STOP-BOALI.bat`** کلیک کنید.
4. روی **`START-BOALI.bat`** دوبار کلیک کنید.
5. مرورگر خودکار باز می‌شود — تمام ۶ ماژول هوش مصنوعی به‌صورت **سبز (`engine live`)** آماده به‌کار خواهند بود.
