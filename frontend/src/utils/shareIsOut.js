// Somebody else can read what is in this share: everybody, or the people it
// was given to.
export default function isOut(share) {
  return ['published', 'circles'].includes(share?.status);
}
