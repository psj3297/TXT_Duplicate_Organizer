//! Matching-block score for Unicode samples, equivalent to SequenceMatcher
//! with autojunk enabled and no user-defined junk. SHA-256 and byte verification
//! never call this library.
use std::collections::HashMap;

fn matches(a: &[u32], b: &[u32], minimum: f64) -> Option<usize> {
    let mut positions: HashMap<u32, Vec<usize>> = HashMap::new();
    for (index, &character) in b.iter().enumerate() {
        positions.entry(character).or_default().push(index);
    }
    if minimum > 0.0 {
        let mut remaining: HashMap<_, _> = positions.iter().map(|(&ch, p)| (ch, p.len())).collect();
        let overlap = a.iter().filter(|ch| {
            if let Some(count) = remaining.get_mut(*ch) {
                if *count > 0 { *count -= 1; return true; }
            }
            false
        }).count();
        if 2.0 * (overlap as f64) / ((a.len()+b.len()) as f64) < minimum {
            return None;
        }
    }
    if b.len() >= 200 {
        let cutoff = b.len()/100 + 1;
        positions.retain(|_, p| p.len() <= cutoff);
    }
    let prepared: Vec<&[usize]> = a.iter().map(|ch| positions.get(ch).map_or(&[][..],Vec::as_slice)).collect();
    let mut epochs = vec![0_usize; b.len()+1];
    let mut lengths = vec![0_usize; b.len()+1];
    let mut epoch = 0;
    let mut stack = vec![(0,a.len(),0,b.len())];
    let mut total = 0;
    while let Some((alo,ahi,blo,bhi)) = stack.pop() {
        let (mut ai,mut bj,mut best) = (alo,blo,0);
        epoch += 1; // Never reuse a predecessor from a different subproblem.
        for (i, candidates) in prepared.iter().enumerate().take(ahi).skip(alo) {
            let start = candidates.partition_point(|&j| j < blo);
            let end = candidates.partition_point(|&j| j < bhi);
            // Descending positions permit in-place update while preserving the
            // previous row's j-1 cell. On ties prefer earliest i, then earliest j.
            for &j in candidates[start..end].iter().rev() {
                let k = if epochs[j] == epoch { lengths[j] + 1 } else { 1 };
                lengths[j+1] = k;
                epochs[j+1] = epoch+1;
                if k > best || (k == best && i+1-k == ai && j+1-k < bj) {
                    (ai,bj,best) = (i+1-k,j+1-k,k);
                }
            }
            epoch += 1;
        }
        // Popular characters can extend a match but cannot anchor one.
        while ai > alo && bj > blo && a[ai-1] == b[bj-1] {
            ai -= 1; bj -= 1; best += 1;
        }
        while ai+best < ahi && bj+best < bhi && a[ai+best] == b[bj+best] { best += 1; }
        total += best;
        if best != 0 {
            if alo < ai && blo < bj { stack.push((alo,ai,blo,bj)); }
            if ai+best < ahi && bj+best < bhi { stack.push((ai+best,ahi,bj+best,bhi)); }
        }
    }
    Some(total)
}

/// Inputs are bounded buffers of UTF-32LE bytes owned by the caller for the
/// duration of this call. Returns -1 on a rejected bound or invalid lengths.
#[no_mangle]
pub unsafe extern "C" fn sample_ratio(a: *const u8, na: usize, b: *const u8, nb: usize, minimum: f64) -> f64 {
    if na > 262_144 || nb > 262_144 || na%4 != 0 || nb%4 != 0 || a.is_null() || b.is_null() { return -1.0; }
    let unpack = |ptr, len| {
        let bytes = unsafe { std::slice::from_raw_parts(ptr,len) };
        bytes.chunks_exact(4).map(|x| u32::from_le_bytes([x[0],x[1],x[2],x[3]])).collect::<Vec<_>>()
    };
    if na+nb == 0 { return 1.0; }
    let (a,b) = (unpack(a,na),unpack(b,nb));
    matches(&a,&b,minimum).map_or(-1.0,|n| 2.0*n as f64/(a.len()+b.len()) as f64)
}
