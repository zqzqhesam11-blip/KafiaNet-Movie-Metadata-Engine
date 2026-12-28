package com.kafianet.shizukubridge;

import android.content.Context;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.DocumentsContract;
import android.system.Os;
import androidx.documentfile.provider.DocumentFile;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.*;
import java.util.*;
import java.util.function.BooleanSupplier;

final class PubgOtgFlashTransfer {
    interface ProgressListener { void onProgress(JSONObject status); }
    static final class NeedsShizukuException extends Exception {
        NeedsShizukuException(String message, Throwable cause) { super(message, cause); }
    }
    static final class DestinationWriteDeniedException extends IOException {
        DestinationWriteDeniedException(String message, Throwable cause) { super(message, cause); }
    }
    static final class SourceReadException extends IOException {
        SourceReadException(String message, Throwable cause) { super(message, cause); }
    }
    private static final class Entry {
        final DocumentFile file; final String path; final long size; final long modified;
        Entry(DocumentFile file, String path) {
            this.file=file; this.path=path; this.size=file.length(); this.modified=Math.max(0L,file.lastModified());
        }
    }
    private static final class Node {
        final DocumentFile file; final String path; final int depth;
        Node(DocumentFile file,String path,int depth){this.file=file;this.path=path;this.depth=depth;}
    }
    private PubgOtgFlashTransfer() {}

    static JSONObject run(Context context, Uri tree, String size, boolean sync, String destination,
            String jobId, ITransferUserService shizuku, BooleanSupplier cancelled,
            BooleanSupplier paused, ProgressListener listener) throws Exception {
        DocumentFile games;
        DocumentFile[] roots;
        try { games=validateGamesTree(context,tree); roots=games.listFiles(); }
        catch(Throwable sourceFailure) { throw sourceReadFailure("games",sourceFailure); }
        if(roots==null) throw sourceReadFailure("games",new IOException("تعذرت قراءة مجلد games."));
        List<DocumentFile> pubgs=new ArrayList<>();
        for(DocumentFile d:roots) if(d.isDirectory()){
            String n=String.valueOf(d.getName()).toLowerCase(Locale.ROOT);
            if(n.contains("pubg")||n.contains("ببجي")) pubgs.add(d);
        }
        if(pubgs.size()!=1) throw new IOException(pubgs.isEmpty()
                ?"لم يتم العثور على مجلد PUBG داخل games."
                :"يوجد أكثر من مجلد PUBG داخل games؛ أوقفنا النقل لتجنب اختيار خاطئ.");
        DocumentFile chosen=findDir(pubgs.get(0),size);
        if(chosen==null) throw new FileNotFoundException("مجلد حجم PUBG المحدد غير موجود على الفلاشة: "+size);
        if("Medium".equalsIgnoreCase(size)||"Low".equalsIgnoreCase(size)){
            chosen=findDir(chosen,"Saved");
            if(chosen==null) throw new FileNotFoundException("مجلد Saved غير موجود داخل نسخة "+size+".");
        }
        if(!"Saved".equalsIgnoreCase(chosen.getName())) throw new SecurityException("المصدر المحدد ليس مجلد Saved.");
        List<Entry> files;
        try { files=manifest(chosen,cancelled,paused); }
        catch(InterruptedException cancelledTransfer) { throw cancelledTransfer; }
        catch(Throwable sourceFailure) { throw sourceReadFailure("Saved",sourceFailure); }
        if(files.isEmpty()) throw new FileNotFoundException("مجلد Saved على الفلاشة فارغ.");
        long total=0; for(Entry e:files){if(e.size<0)throw new IOException("تعذر قراءة حجم ملف "+e.path);total=Math.addExact(total,e.size);}
        File root=new File(destination).getCanonicalFile();
        if(shizuku==null){
            try { return copyApp(context,files,root,total,sync,cancelled,paused,listener); }
            catch (DestinationWriteDeniedException denied) {
                throw new NeedsShizukuException("Android رفض الكتابة إلى PUBG Saved؛ سنكمل عبر Shizuku.",denied);
            }
        }
        return copyShizuku(context,files,root.getAbsolutePath(),total,sync,jobId,shizuku,cancelled,paused,listener);
    }

    private static DocumentFile validateGamesTree(Context context,Uri uri)throws Exception{
        if(uri==null||!DocumentsContract.isTreeUri(uri)
                ||!"com.android.externalstorage.documents".equals(uri.getAuthority()))
            throw new SecurityException("اختر مجلد games من فلاشة OTG.");
        String id=DocumentsContract.getTreeDocumentId(uri);int colon=id==null?-1:id.indexOf(':');
        if(colon<=0||colon==id.length()-1)throw new SecurityException("تعذر تحديد وحدة الفلاشة.");
        if("primary".equalsIgnoreCase(id.substring(0,colon)))
            throw new SecurityException("اختر games من الفلاشة الخارجية وليس الذاكرة الداخلية.");
        if(!"games".equalsIgnoreCase(id.substring(colon+1).replace('\\','/')))
            throw new SecurityException("يجب اختيار مجلد games نفسه.");
        DocumentFile root=DocumentFile.fromTreeUri(context,uri);
        if(root==null||!root.isDirectory()||!"games".equalsIgnoreCase(root.getName()))
            throw new SecurityException("مجلد games المختار غير صالح أو لم تعد الفلاشة متصلة.");
        return root;
    }
    private static DocumentFile findDir(DocumentFile root,String wanted)throws Exception{
        DocumentFile[] children=root.listFiles();
        if(children==null)throw new IOException("فُصلت فلاشة OTG أو تعذرت قراءة مجلد games.");
        for(DocumentFile d:children)if(d.isDirectory()&&wanted.equalsIgnoreCase(String.valueOf(d.getName())))return d;
        return null;
    }
    private static List<Entry> manifest(DocumentFile root,BooleanSupplier cancelled,BooleanSupplier paused)throws Exception{
        List<Entry> out=new ArrayList<>();ArrayDeque<Node> todo=new ArrayDeque<>();todo.add(new Node(root,"",0));
        while(!todo.isEmpty()){
            check(cancelled,paused);Node n=todo.removeFirst();if(n.depth>64)throw new IOException("مجلدات PUBG متداخلة أكثر من الحد الآمن.");
            DocumentFile[] children=n.file.listFiles();if(children==null)throw new IOException("تعذرت قراءة مجلد Saved من الفلاشة.");
            for(DocumentFile d:children){
                check(cancelled,paused);String name=d.getName();
                if(name==null||name.isEmpty()||name.equals(".")||name.equals("..")||name.contains("/")||name.contains("\\")||name.contains(":"))
                    throw new SecurityException("اسم ملف غير آمن داخل PUBG.");
                String path=n.path.isEmpty()?name:n.path+"/"+name;
                if(d.isDirectory())todo.add(new Node(d,path,n.depth+1));
                else if(d.isFile()){out.add(new Entry(d,path));if(out.size()>500000)throw new IOException("عدد الملفات تجاوز الحد الآمن.");}
            }
        }return out;
    }
    private static JSONObject status(String state,boolean success,long total,long copied,int files,int done,int skipped,long start,String error)throws Exception{
        JSONObject j=new JSONObject();j.put("state",state);j.put("success",success);j.put("error",error==null?"":error);
        j.put("totalBytes",total);j.put("copiedBytes",copied);j.put("totalFiles",files);j.put("copiedFiles",done);
        j.put("skippedFiles",skipped);j.put("percent",total>0?Math.min(100,(int)(copied*100L/total)):(success?100:0));
        j.put("bytesPerSecond",copied*1000L/Math.max(1,System.currentTimeMillis()-start));return j;
    }
    private static void emit(ProgressListener l,JSONObject j){if(l!=null)l.onProgress(j);}
    private static void check(BooleanSupplier cancelled,BooleanSupplier paused)throws InterruptedException{
        if(cancelled!=null&&cancelled.getAsBoolean())throw new InterruptedException("تم إلغاء نسخ PUBG من الفلاشة.");
        while(paused!=null&&paused.getAsBoolean()){
            if(cancelled!=null&&cancelled.getAsBoolean())throw new InterruptedException("تم إلغاء نسخ PUBG من الفلاشة.");
            Thread.sleep(120L);
        }
    }
    private static File target(File root,String relative)throws Exception{
        if(relative.startsWith("/")||relative.contains(":")||relative.contains("\\.."))
            throw new SecurityException("مسار ملف غير آمن.");
        File f=new File(root,relative).getCanonicalFile();
        if(!f.getPath().startsWith(root.getCanonicalPath()+File.separator))throw new SecurityException("محاولة كتابة خارج Saved.");
        return f;
    }
    private static boolean matches(File t,Entry e){return t.isFile()&&t.length()==e.size&&t.lastModified()/1000L==e.modified/1000L;}
    private static SourceReadException sourceReadFailure(String path, Throwable cause) {
        String detail = cause == null ? "" : String.valueOf(cause.getMessage());
        return new SourceReadException("فُصلت فلاشة OTG أو تعذرت قراءة ملف المصدر " + path
                + ". أعد توصيل الفلاشة وتأكد من بقاء مجلد games متاحًا."
                + (detail.isEmpty() ? "" : " التفاصيل: " + detail), cause);
    }

    private static boolean permissionDenied(Throwable t){
        for(Throwable x=t;x!=null;x=x.getCause()){
            String s=String.valueOf(x.getMessage()).toLowerCase(Locale.ROOT);
            if(x instanceof SecurityException||s.contains("permission denied")||s.contains("operation not permitted")||s.contains("eacces")||s.contains("eperm"))return true;
        }return false;
    }

    private static JSONObject copyApp(Context c,List<Entry> files,File root,long total,boolean sync,
            BooleanSupplier cancelled,BooleanSupplier paused,ProgressListener listener)throws Exception{
        long start=System.currentTimeMillis(),copied=0;int done=0,skipped=0;
        emit(listener,status("running",false,total,copied,files.size(),done,skipped,start,""));
        for(Entry e:files){
            check(cancelled,paused);
            File dest=target(root,e.path),parent=dest.getParentFile();
            try {
                if(!parent.isDirectory()&&!parent.mkdirs()&&!parent.isDirectory()) {
                    if(!parent.canWrite()) throw new DestinationWriteDeniedException(
                            "Android denied creating PUBG destination folder: "+parent,
                            new IOException("Destination directory is not writable."));
                    throw new IOException("تعذر إنشاء مجلد الوجهة: "+parent);
                }
            } catch(SecurityException denied) {
                throw new DestinationWriteDeniedException("Android denied creating PUBG destination folder: "+parent,denied);
            }
            if(sync&&matches(dest,e)){
                copied+=e.size;done++;skipped++;
                emit(listener,status("running",false,total,copied,files.size(),done,skipped,start,e.file.getName()));
                continue;
            }
            File part=new File(parent,"."+dest.getName()+".kafianet-"+UUID.randomUUID().toString().replace("-","")+".part");
            long written=0;
            InputStream source;
            try {
                source=c.getContentResolver().openInputStream(e.file.getUri());
                if(source==null)throw new FileNotFoundException("تعذر فتح "+e.path);
            } catch(Throwable sourceFailure) {
                throw sourceReadFailure(e.path,sourceFailure);
            }
            FileOutputStream output;
            try { output=new FileOutputStream(part); }
            catch(Throwable destinationFailure) {
                try { source.close(); } catch(Exception ignored) {}
                if(permissionDenied(destinationFailure)) throw new DestinationWriteDeniedException(
                        "Android رفض إنشاء ملف مؤقت داخل PUBG Saved: "+part,destinationFailure);
                if(destinationFailure instanceof Exception)throw (Exception)destinationFailure;
                throw new RuntimeException(destinationFailure);
            }
            try(InputStream in=source;FileOutputStream out=output){
                byte[] b=new byte[1024*1024];int n;
                while(true){
                    try { n=in.read(b); }
                    catch(Throwable sourceFailure) { throw sourceReadFailure(e.path,sourceFailure); }
                    if(n==-1)break;
                    check(cancelled,paused);
                    if(n==0)continue;
                    if(written+n>e.size)throw sourceReadFailure(e.path,new IOException("تغير حجم ملف المصدر أثناء النقل."));
                    try { out.write(b,0,n); }
                    catch(Throwable destinationFailure) {
                        if(permissionDenied(destinationFailure)) throw new DestinationWriteDeniedException(
                                "Android رفض كتابة ملف داخل PUBG Saved: "+dest,destinationFailure);
                        if(destinationFailure instanceof Exception)throw (Exception)destinationFailure;
                        throw new RuntimeException(destinationFailure);
                    }
                    written+=n;
                    emit(listener,status("running",false,total,copied+written,files.size(),done,skipped,start,e.file.getName()));
                }
                try { out.flush(); }
                catch(Throwable destinationFailure) {
                    if(permissionDenied(destinationFailure)) throw new DestinationWriteDeniedException(
                            "Android رفض إنهاء كتابة الملف داخل PUBG Saved: "+dest,destinationFailure);
                    if(destinationFailure instanceof Exception)throw (Exception)destinationFailure;
                    throw new RuntimeException(destinationFailure);
                }
            } catch(Throwable failure) {
                try { if(part.exists())part.delete(); } catch(Throwable ignored) {}
                if(failure instanceof Exception)throw (Exception)failure;
                throw new RuntimeException(failure);
            }
            if(written!=e.size){
                try { part.delete(); } catch(Throwable ignored) {}
                throw sourceReadFailure(e.path,new IOException("لم يصل كامل محتوى الملف من الفلاشة."));
            }
            try { Os.rename(part.getAbsolutePath(),dest.getAbsolutePath()); }
            catch(Throwable destinationFailure) {
                try { if(part.exists())part.delete(); } catch(Throwable ignored) {}
                if(permissionDenied(destinationFailure)) throw new DestinationWriteDeniedException(
                        "Android رفض اعتماد الملف داخل PUBG Saved: "+dest,destinationFailure);
                if(destinationFailure instanceof Exception)throw (Exception)destinationFailure;
                throw new RuntimeException(destinationFailure);
            }
            if(e.modified>0)dest.setLastModified(e.modified);
            copied+=e.size;done++;
            emit(listener,status("running",false,total,copied,files.size(),done,skipped,start,e.file.getName()));
        }
        return status("complete",true,total,total,files.size(),files.size(),skipped,start,"");
    }

    private static JSONObject copyShizuku(Context c,List<Entry> files,String destination,long total,boolean sync,
            String jobId,ITransferUserService service,BooleanSupplier cancelled,BooleanSupplier paused,ProgressListener listener)throws Exception{
        if(!service.beginDirectStreamJob(jobId,destination,total,files.size()))throw new IOException("تعذر بدء نقل Shizuku.");
        boolean finished=false;
        try{
            Set<String> skipped=new HashSet<>();
            if(sync){
                for(int offset=0;offset<files.size();offset+=256){
                    check(cancelled,paused);JSONArray batch=new JSONArray();int end=Math.min(files.size(),offset+256);
                    for(int i=offset;i<end;i++){Entry e=files.get(i);batch.put(new JSONObject().put("path",e.path).put("size",e.size).put("modifiedMs",e.modified));}
                    JSONObject checked=new JSONObject(service.checkDirectStreamFiles(jobId,destination,batch.toString()));
                    if(!checked.optBoolean("ok",false))throw new IOException(checked.optString("error","فشل فحص Sync."));
                    JSONArray items=checked.optJSONArray("skipped");if(items!=null)for(int k=0;k<items.length();k++)skipped.add(items.getString(k));
                }
            }
            for(Entry e:files){
                check(cancelled,paused);if(skipped.contains(e.path)){emit(listener,new JSONObject(service.getCopyStatus(jobId)));continue;}
                String fileId=UUID.randomUUID().toString().replace("-","");ParcelFileDescriptor[] pipe=ParcelFileDescriptor.createPipe();
                boolean accepted;
                try{accepted=service.startDirectStreamFile(jobId,fileId,destination,e.path,e.size,e.modified,pipe[0]);}
                finally{try{pipe[0].close();}catch(Exception ignored){}}
                if(!accepted){try{pipe[1].close();}catch(Exception ignored){}String detail=service.getLastStartError();throw new IOException(detail==null||detail.isEmpty()?"تعذر بدء كتابة "+e.path:detail);}
                long written=0;Throwable failure=null;
                try(InputStream in=c.getContentResolver().openInputStream(e.file.getUri());OutputStream out=new ParcelFileDescriptor.AutoCloseOutputStream(pipe[1])){
                    if(in==null)throw new FileNotFoundException("تعذر فتح "+e.path);
                    byte[] b=new byte[1024*1024];int n;
                    while((n=in.read(b))!=-1){
                        check(cancelled,paused);
                        if(n==0)continue;
                        if(written+n>e.size)throw new IOException("تغير حجم "+e.path);
                        out.write(b,0,n);
                        written+=n;
                        JSONObject progressStatus=new JSONObject(service.getCopyStatus(jobId));
                        progressStatus.put("currentFile",e.file.getName());
                        emit(listener,progressStatus);
                    }
                    out.flush();
                }catch(Throwable x){failure=x;try{pipe[1].close();}catch(Exception ignored){}}
                JSONObject fileStatus=new JSONObject(service.getDirectStreamFileStatus(fileId));
                if(failure!=null){if(failure instanceof Exception)throw (Exception)failure;throw new RuntimeException(failure);}
                if(written!=e.size||!"complete".equals(fileStatus.optString("state")))throw new IOException(fileStatus.optString("error","فشل كتابة "+e.path));
                JSONObject current=new JSONObject(service.getCopyStatus(jobId));current.put("currentFile",e.file.getName());emit(listener,current);
            }
            JSONObject result=new JSONObject(service.getCopyStatus(jobId));
            if(result.optInt("copiedFiles",0)!=files.size())throw new IOException("لم يؤكد Shizuku اكتمال جميع الملفات.");
            service.finishDirectStreamJob(jobId);finished=true;result=new JSONObject(service.getCopyStatus(jobId));
            result.put("state","complete");result.put("success",true);result.put("percent",100);return result;
        }finally{if(!finished){try{service.cancelCopy(jobId);}catch(Exception ignored){}try{service.finishDirectStreamJob(jobId);}catch(Exception ignored){}}}
    }
}
